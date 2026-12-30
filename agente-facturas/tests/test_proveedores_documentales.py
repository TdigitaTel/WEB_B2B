"""Prueba las plantillas confirmadas y sus límites, sin utilizar API."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from app.documentos_ia.proveedores_documentales import (
    reconocer_potermic, reconocer_tegasca, detalle_potermic, revalidar_proveedor)
from app.documentos_ia.pedidos import validar_pedidos_cliente, pedidos_para_exit
from app.documentos_ia.materiales import procesar_materiales
from app.documentos_ia.estado_informe import estado_documento_informe
from app.documentos_ia.configuracion import VERSION_DETALLE
from cache_pruebas import preparar_cache_pruebas

# Textos de regresión mínimos con la disposición de los documentos vistos;
# datos de operaciones ficticias para verificar que las reglas generalizan.
POTERMIC = """Ventas - Envío
BERMUDEZ ULLOA SANXENXO                           Pág. 1 de 1
LG. FORXAN Nº61
ADINA                                      POTERMIC, S.A.
36979 SANXENXO                             08780 PALLEJA
Venta a-Nº cliente        153747
Fecha del documento       17 de diciembre de 2026
Número de envío           AV1234567         Nº Reg. IVA       A58868035
Fecha de envío            17/12/26
N.º pedido compra         SX/6.000.671 RESTOS
Nuestro n.º documento     PV1234567
Nº               Descripción                         Cantidad        Precio     % Dto.   Importe
218217           VÁLVULA DE PRUEBA                       3 UDS        20,00      50       30,00

Base imponible                    30,00
Importe IVA+RE (21%)               6,30
Total EUR IVA+RE incl.            36,30
"""
TEGASCA = """Inscrita en el Registro Mercantil - C.I.F. B-36.175.727
SUMINISTROS BERMUDEZ ULLOA S.L.
AVDA.ALMEIRAS 21 - ALMEIRAS
15174 CULLEREDO
N.I.F Bi5794092
tegasca@tegasca.com
FACTURA FECHA CODIGO CLIENTE
A 1888 14/11/26 43000808
CODIGO DESCRIPCION CANTIDAD PRECIO DTO. TOTAL
ALBARAN A-3182 FECHA 03/11/2026
301131308 MATERIAL DE PRUEBA 1,00 100,000 100,00
BRUTO % DTO PP IMPORTE PORTES BASE IMPONIBLE % IVA IMPORTE % RE IMPORTE TOTAL
100,00 100,00 21,00 21,00 121,00
Vencimiento 12/01/27 121,00
"""


class TestProveedoresDocumentales(TestCase):
    def test_potermic_envio_y_pedido_distintos(self):
        f = reconocer_potermic(POTERMIC)
        self.assertEqual(f["clasificacion"],"albaran_proveedor")
        self.assertEqual(f["numero_documento"],"AV1234567")
        self.assertEqual(f["referencia_pedido"],"SX/6.000.671")
        self.assertEqual(f["fecha_documento"],"2026-12-17")
        self.assertEqual(f["importe_total"],"36.30")
        self.assertIn("NIF no impreso",f["origen_nif_destinatario"])
        d = detalle_potermic(POTERMIC,f)
        self.assertEqual(d["lineas"][0]["cantidad"],"3")
        self.assertEqual(d["lineas"][0]["referencia_material"],"218217")
        self.assertTrue(d["tabla_completa"])
        self.assertIsNone(reconocer_potermic(POTERMIC.replace("BERMUDEZ ULLOA SANXENXO","CLIENTE OTRO")))
        self.assertIsNone(reconocer_potermic(POTERMIC.replace("Ventas - Envío","Presupuesto")))
        self.assertIsNone(detalle_potermic(POTERMIC.replace("50       30,00","50       29,00"),f))

    def test_tegasca_margen_y_ocr_fecha(self):
        f = reconocer_tegasca(TEGASCA)
        self.assertEqual(f["emisor_nif"],"B36175727")
        self.assertEqual(f["destinatario_nif"],"B15794092")
        self.assertEqual(f["numero_documento"],"A 1888")
        self.assertEqual(f["fecha_documento"],"2026-11-14")
        self.assertEqual(f["estado"],"Clasificado")
        self.assertEqual(f["importe_total"],"121.00")
        self.assertIsNone(reconocer_tegasca(TEGASCA.replace("Bi5794092","B25794092")))
        self.assertIsNone(reconocer_tegasca(TEGASCA.replace("SUMINISTROS BERMUDEZ ULLOA S.L.","OTRO RECEPTOR")))
        self.assertIsNone(reconocer_tegasca(TEGASCA.replace("03/11/2026","03/11/25")))
        mala = TEGASCA.replace("21,00 121,00","21,00 111,00")
        self.assertEqual(reconocer_tegasca(mala)["estado"],"Clasificado - revisar")
        self.assertNotIn("importe_total",reconocer_tegasca(mala))

    def test_cache_albaran_recuperado_y_detalle_sin_ia(self):
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            db = preparar_cache_pruebas(raiz/"estado.sqlite3")
            f = dict(sha256="a"*64, archivo_original="a.pdf", estado="Pendiente", clasificacion="pendiente")
            with patch("app.documentos_ia.proveedores_documentales.reconocer", wraps=__import__("app.documentos_ia.proveedores_documentales",fromlist=["reconocer"]).reconocer) as regla:
                self.assertTrue(revalidar_proveedor(f, raiz/"a.pdf", db, "modelo", lambda *a, **k:(POTERMIC,"Texto PDF")))
                self.assertTrue(revalidar_proveedor(f, raiz/"a.pdf", db, "modelo", lambda *a, **k: self.fail("No debe releer")))
                regla.assert_called_once()
            procesar_materiales([f], raiz, db, "modelo", "", 0, False, True, False, False)
            self.assertEqual(f["estado_detalle"],"Detalle corroborado")
            self.assertEqual(f["pedidos_bermudez_candidatos"],"6000671")
            self.assertEqual(estado_documento_informe(f)[0],"Clasificado")
            db.close()

    def test_segunda_lectura_tegasca_y_cache(self):
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            db = preparar_cache_pruebas(raiz/"estado.sqlite3")
            f = dict(sha256="b"*64, estado="Pendiente", clasificacion="pendiente")
            mala = TEGASCA.replace("21,00 121,00","21,00 111,00")
            llamadas = []
            def leer(*a, **k):
                llamadas.append(k)
                return (TEGASCA if k.get("escala_ocr")==3600 else mala, "OCR")
            self.assertTrue(revalidar_proveedor(f, raiz/"b.pdf", db, "modelo", leer))
            self.assertTrue(revalidar_proveedor(f, raiz/"b.pdf", db, "modelo", leer))
            self.assertEqual(len(llamadas),2)
            self.assertEqual(f["importe_total"],"121.00")
            db.close()

    def test_egb_referencia_con_dominio_y_emisor_sin_nif(self):
        f = dict(clasificacion="albaran_proveedor", destinatario_nif="B15794092",
                 emisor_nombre="EGB, representación", numero_documento="600210059")
        formatos = [
            "www.egbgroup.com\n     REFERENCIA                   REFERENCIA AUXILIAR\n     6002.433",
            "egbgroup.com\nREFERENCIA\n6002.433\nREFERENCIA AUXILIAR",
            "egbgroup.com\nREFERENCIA: 6002.433\nREFERENCIA AUXILIAR",
        ]
        for texto in formatos:
            pedidos_para_exit(f, validar_pedidos_cliente([],texto,fila=f))
            self.assertEqual(f["pedidos_bermudez_candidatos"],"6002433")
            self.assertEqual(f["pedido_bermudez_impreso"],"6002.433")
        pedidos_para_exit(f, validar_pedidos_cliente([], "egbgroup.com\nREFERENCIA             REFERENCIA AUXILIAR\n                       6002.444",fila=f))
        self.assertEqual(f["pedidos_bermudez_candidatos"],"")
