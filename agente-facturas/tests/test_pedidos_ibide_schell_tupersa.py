"""Formatos de pedido y datos maestros confirmados en el piloto."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from cache_pruebas import preparar_cache_pruebas
from test_versiones_documento import factura
from app.documentos_ia.pedidos import validar_pedidos_cliente, pedidos_para_exit
from app.documentos_ia.catalogo_proveedores import completar_nombre_proveedor
from app.documentos_ia.fecha_documento_local import recuperar_fecha_emision
from app.documentos_ia.revisiones import aplicar_revisiones, preparar_revisiones
from app.documentos_ia.estado_informe import estado_documento_informe


def ibide(**cambios):
    fila = factura("a", "FA26/14221", emisor_nif="B54982723", emisor_nombre="",
                   estado="Pendiente", fecha_documento="",
                   motivo="Nombre del proveedor no corroborado; se agrupa por NIF; Número o fecha sin evidencia",
                   observacion_visual="emisor_nombre: Ibide Fitting Plastic S.L.",
                   base_imponible="3443.10", iva="723.05", importe_total="4166.15")
    fila.update(cambios)
    return fila


class TestFormatosPedidos(TestCase):
    def comprobar(self, fila, texto, referencia, candidato):
        pedidos_para_exit(fila, validar_pedidos_cliente([], texto, fila=fila))
        self.assertEqual(fila["pedido_bermudez_impreso"], referencia)
        self.assertEqual(fila["pedidos_bermudez_candidatos"], candidato)
        if referencia:
            self.assertEqual(fila["estado_pedidos_bermudez"], "Pedido cliente corroborado; cotejar en EXIT")

    def test_schell_referencia_cliente_titulo_centrado(self):
        textos = ("   Referencia Cliente\nSD / 6.000.690",
                  "|  Referencia Cliente  |\n|----------------------|\n| SD / 6.000.690       |",
                  "       Referencia Cliente          Nº Factura\nSD / 6.000.690                   FV26/11239")
        for texto in textos:
            with self.subTest(texto=texto):
                self.comprobar(factura(), texto, "SD / 6.000.690", "6000690")

    def test_tupersa_pedido_explicito_formato_bu(self):
        self.comprobar(factura(), "Pedido: AL/6002395", "AL/6002395", "6002395")
        self.comprobar(factura(), "Pedido: SO2609324", "", "")
        self.comprobar(factura(), "Pedido: 8120244", "", "")

    def test_ibide_numero_es_pedido_confirmado_por_proveedor(self):
        self.comprobar(ibide(), "Nº AL/6.002.400.", "AL/6.002.400", "6002400")
        self.comprobar(ibide(), "Nº AL/6.002.400", "AL/6.002.400", "6002400")
        self.comprobar(ibide(), "Factura Nº AL/6.002.400", "", "")
        self.comprobar(factura(), "Nº AL/6.002.400", "", "")
        self.comprobar(ibide(numero_documento="AL/6.002.400"), "Nº AL/6.002.400", "", "")
        self.comprobar(ibide(), "Nº 8120244", "", "")

    def test_ibide_catalogo_verifica_nombre_pero_no_fecha(self):
        fila = ibide()
        with TemporaryDirectory() as carpeta:
            db = preparar_cache_pruebas(Path(carpeta)/"estado.sqlite3")
            preparar_revisiones(db)
            efectiva = aplicar_revisiones(db, [fila])[0]
            db.close()
        self.assertEqual(efectiva["emisor_nombre"], "Ibide Fitting Plastic S.L.")
        self.assertEqual(efectiva["origen_nombre_proveedor"], "Catálogo fiscal confirmado por el usuario, NIF B54982723")
        self.assertEqual(efectiva["motivo"], "Fecha del documento no corroborada")
        self.assertEqual(estado_documento_informe(efectiva)[0], "Pendiente")
        self.assertEqual(fila["emisor_nombre"], "")

    def test_ibide_fecha_explicita_y_nombre_quitan_incidencias(self):
        fila = ibide()
        # Fecha ficticia para verificar la regla; no se presupone la fecha real.
        self.assertTrue(recuperar_fecha_emision(fila, "Factura FA26/14221\nFecha de factura: 18/12/2026\nVencimiento: 17/01/2027"))
        self.assertTrue(completar_nombre_proveedor(fila))
        self.assertEqual(fila["fecha_documento"], "2026-12-18")
        self.assertEqual(estado_documento_informe(fila)[0], "Clasificado")
        self.assertEqual(fila["motivo"], "")

    def test_fecha_no_deduce_vencimiento_ni_pedido(self):
        for texto in ("Factura FA26/14221\nFecha vencimiento: 17/01/2027",
                      "Factura FA26/14221\nFecha pedido: 17/12/2026",
                      "Factura FA26/14221\nAlbarán 123456\nFecha: 18/12/2026",
                      "Factura FA26/14221\nFecha factura: 17/12/2026\nFecha factura: 18/12/2026"):
            fila = ibide()
            self.assertFalse(recuperar_fecha_emision(fila, texto))
            self.assertEqual(fila["fecha_documento"], "")
