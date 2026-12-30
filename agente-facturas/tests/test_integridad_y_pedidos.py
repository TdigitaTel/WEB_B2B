"""Regresiones de integridad, EGB, Tiemme y la tabla multipedido ETOOS."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

from app.documentos_ia import materiales, configuracion
from app.documentos_ia.integridad_materiales import confirmar_integridad_local
from app.documentos_ia.pedidos import validar_pedidos_cliente, pedidos_para_exit, asociar_pedidos_etoos
from app.documentos_ia.catalogo_proveedores import completar_nombre_proveedor
from app.documentos_ia.informes import generar_informe_html
from app.documentos_ia.versiones_documento import comparar_versiones, EQUIVALENTES, INCOMPLETOS
from test_versiones_documento import factura
from cache_pruebas import preparar_cache_pruebas

CABECERA = f"{'Artículo':<15}{'Descripción':<33}{'Cantidad':<12}{'Ud.':<7}{'Precio ud.':<15}Importe neto"
FILA = f"{'LOTERIA':<15}{'LOTERIA':<33}{'40,00':>8}{'':4}{'U':<7}{'10,00':>10}{'400,00':>15}"
FILA_EXTRA = FILA.replace("LOTERIA", "OTRO   ")
PDF = CABECERA + "\n" + " " * 15 + "Albarán 22 0.2026/2610330\n" + FILA + "\n\n\nTotal factura 400,00"
ETOOS = ("--- PÁGINA 1 ---\nCÓDIGO      DESCRIPCIÓN                    REFERENCIA     CANTIDAD\n"
         "05208108    ROYAL BLANCO SOFT              Ped.            1\n"
         "                                           ST/6.000.740-Ema\n"
         "02014014    MERIDIAN GRIS                  Ped. SD/6.000.836-Email 02.12\n"
         "02054108    ALTAIR BLANCO                  Ped. SD/6.000.836-Email 02.12\n"
         "--- PÁGINA 2 ---\n"
         "02170062    VELARA ROSA                    Ped. AL/6.002.344-Ema\n"
         "05025108    VERANDA BLANCO                 Ped. AL/6.002.347-Email 04.12")


def linea(referencia="LOTERIA", pagina="1", cantidad="40"):
    return dict(referencia_material=referencia, descripcion_material=referencia,
                cantidad=cantidad, pagina=pagina, estado_linea="Corroborada", motivo_linea="",
                unidad="U", referencia_albaran="22 0.2026/2610330")


def detalle():
    return dict(lineas=[linea()], tabla_completa=False, estado_detalle="Revisar detalle",
                motivo_detalle="No se ha podido confirmar toda la tabla")


class TestIntegridad(TestCase):
    def test_tabla_una_linea_con_espacio_y_total(self):
        r = detalle()
        self.assertTrue(confirmar_integridad_local(r, PDF))
        self.assertTrue(r["tabla_completa"])
        self.assertEqual(r["estado_detalle"], "Detalle corroborado")
        self.assertIn("1 línea(s)", r["origen_integridad_detalle"])

    def test_hueco_no_oculta_otra_fila(self):
        r = detalle()
        self.assertFalse(confirmar_integridad_local(r, CABECERA+"\n"+FILA+"\n\n"+FILA_EXTRA+"\n\nTotal factura 500,00"))
        self.assertFalse(r["tabla_completa"])

    def test_repeticion_de_lineas_se_cuenta(self):
        r = detalle()
        self.assertFalse(confirmar_integridad_local(r, CABECERA+"\n"+FILA+"\n\n"+FILA+"\n\nTotal factura 800,00"))
        r["lineas"].append(linea())
        self.assertTrue(confirmar_integridad_local(r, CABECERA+"\n"+FILA+"\n\n"+FILA+"\n\nTotal factura 800,00"))

    def test_tabla_con_paginas_y_cantidad_diferente(self):
        r = detalle()
        self.assertFalse(confirmar_integridad_local(r, "--- PÁGINA 1 ---\n"+PDF+"\n--- PÁGINA 2 ---\n"+PDF))
        self.assertFalse(confirmar_integridad_local(r, PDF.replace("40,00", "41,00")))
        r["lineas"][0]["estado_linea"] = "Revisar"
        r["lineas"][0]["motivo_linea"] = "Cantidad no corroborada"
        self.assertFalse(confirmar_integridad_local(r, PDF))

    def test_motivo_ilegibilidad_no_se_ignora(self):
        r = detalle()
        r["motivo_detalle"] = "Tabla truncada en la última página"
        self.assertFalse(confirmar_integridad_local(r, PDF))

    def test_equivalencia_existente_usa_integridad_confirmada(self):
        a,b = factura("a"),factura("b")
        for f in (a,b):
            f["lineas_materiales"] = [linea()]
        b["tabla_completa_detalle"] = False
        self.assertEqual(comparar_versiones(a,b)[0], EQUIVALENTES)
        a["tabla_completa_detalle"] = False
        self.assertEqual(comparar_versiones(a,b)[0], INCOMPLETOS)
        r = detalle()
        self.assertTrue(confirmar_integridad_local(r, PDF))
        b["tabla_completa_detalle"] = r["tabla_completa"]
        self.assertEqual(comparar_versiones(a,b)[0], EQUIVALENTES)

    def test_cache_revalida_sin_ia_y_persiste(self):
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            db = preparar_cache_pruebas(raiz/"estado.sqlite3")
            f = factura()
            clave = (f["sha256"], "modelo", configuracion.VERSION_DETALLE)
            db.execute(materiales.SQL_GUARDAR_ANALISIS, (*clave, json.dumps(detalle()), "{}"))
            db.commit()
            with patch.object(materiales, "leer_pdf", return_value=(PDF,"Texto PDF")), patch.object(materiales, "analizar_materiales_ia") as api:
                materiales.procesar_materiales([f], raiz, db, "modelo", "", 0, False, True, False, False)
                api.assert_not_called()
            self.assertTrue(f["tabla_completa_detalle"])
            self.assertTrue(json.loads(db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?",clave).fetchone()[0])["tabla_completa"])
            db.close()


class TestPedidos(TestCase):
    def comprobar(self, fila, texto, numeros):
        pedidos = validar_pedidos_cliente([], texto, fila=fila)
        pedidos_para_exit(fila, pedidos)
        self.assertEqual(fila["pedidos_bermudez_candidatos"], numeros)
        return pedidos

    def test_egb_referencia_no_auxiliar(self):
        f = factura(emisor_nombre="EGB", clasificacion="albaran_proveedor", numero_documento="600210059")
        self.comprobar(f, "REFERENCIA               REFERENCIA AUXILIAR\n6002.433                 6002.444", "6002433")
        self.assertEqual(f["pedido_bermudez_impreso"],"6002.433")
        self.comprobar(f, "          REFERENCIA               REFERENCIA AUXILIAR\n          6002.433", "6002433")
        self.comprobar(f, "REFERENCIA               REFERENCIA AUXILIAR\n                         6002.444", "")
        self.comprobar(factura(), "REFERENCIA               REFERENCIA AUXILIAR\n6002.433", "")

    def test_tiemme_su_pedido_no_fecha_ni_pedido_proveedor(self):
        f = factura()
        self.comprobar(f, "Ns.Pedido O260001348 10/12/26 Su Pedido SX/6.000.661 10/12/26", "6000661")
        self.assertEqual(f["pedido_bermudez_impreso"], "SX/6.000.661")

    def test_etoos_todas_las_paginas_y_asociaciones(self):
        f = factura(emisor_nif="A20062188", emisor_nombre="ETOOS")
        ps = self.comprobar(f, ETOOS, "6000740 | 6000836 | 6002344 | 6002347")
        lineas = [linea("05208108"), linea("02014014"), linea("02054108"),
                  linea("02170062","2"), linea("05025108","2")]
        asociar_pedidos_etoos(lineas, ps, f)
        self.assertEqual([l["pedido_cliente_linea"] for l in lineas],
                         ["ST/6.000.740","SD/6.000.836","SD/6.000.836","AL/6.002.344","AL/6.002.347"])
        self.assertTrue(completar_nombre_proveedor(f))
        self.assertEqual(f["emisor_nombre"], "Sucesores de Juan Eizaguirre, S.A.")
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), [f], {}).read_text()
            self.assertIn('<summary>4 pedidos</summary>',html)
            self.assertIn("6000740 | 6000836 | 6002344 | 6002347", html)
        self.comprobar(factura(), ETOOS, "")
