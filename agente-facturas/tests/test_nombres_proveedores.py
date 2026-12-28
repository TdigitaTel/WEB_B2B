"""Pruebas de razón social por NIF, sin acceso a los documentos de la empresa."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from app.documentos_ia.nombres_proveedores import consolidar_nombres, MOTIVO_NOMBRE
from app.documentos_ia.proveedores_informe import agrupar_documentos
from app.documentos_ia.informes import generar_informe_html
from app.documentos_ia.estado_informe import estado_documento_informe


def factura(h, numero, **cambios):
    fila = dict(sha256=h*64, archivo_original=h+".pdf",
                emisor_nif="B70571575", emisor_nombre="",
                destinatario_nif="B15794092", destinatario_nombre="SUMINISTROS BERMUDEZ ULLOA, S.L.",
                numero_documento=numero, fecha_documento="2026-12-21",
                tipo_documento="factura", clasificacion="factura_proveedor",
                estado="Clasificado - revisar", validacion_importes="Cuadra",
                motivo=MOTIVO_NOMBRE, estado_detalle="Detalle corroborado",
                observacion_visual="emisor_nombre: POWERTECH MANUFACTURER S.L.")
    fila.update(cambios)
    return fila


class TestNombresProveedor(TestCase):
    def test_agrupa_con_nombre_propuesto_sin_ocultar_alerta(self):
        fila = factura("a", "FA26/14221", estado="Pendiente",
                       motivo=MOTIVO_NOMBRE+"; Número o fecha sin evidencia", fecha_documento="",
                       emisor_nif="B54982723", observacion_visual="emisor_nombre: Ibide Fitting Plastic S.L.")
        consolidar_nombres([fila])
        grupo = agrupar_documentos([fila])[0]
        self.assertEqual(grupo["nombre"], "Ibide Fitting Plastic S.L.")
        self.assertTrue(grupo["nombre_propuesto"])
        self.assertEqual(fila["estado"], "Pendiente")
        self.assertEqual(fila["emisor_nombre"], "")
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), [fila], {}).read_text()
            self.assertIn('<strong class="dato-propuesto">Ibide Fitting Plastic S.L.</strong>', html)
            self.assertIn("B54982723 · Nombre por verificar", html)

    def test_concordancia_powertech_en_distintas_facturas(self):
        a,b = factura("a","FTA-1225-26"),factura("b","FTA-1232-26")
        consolidar_nombres([a,b])
        self.assertEqual(a["emisor_nombre"], "POWERTECH MANUFACTURER S.L.")
        self.assertEqual(a["estado"], "Clasificado")
        self.assertEqual(b["motivo"], "")
        self.assertIn("2 documentos", b["origen_nombre_proveedor"])
        self.assertEqual(agrupar_documentos([a,b])[0]["nif"], "B70571575")

    def test_dos_pdf_de_una_factura_no_son_dos_pruebas(self):
        a,b = factura("a","F-1"),factura("b","F-1")
        consolidar_nombres([a,b])
        self.assertFalse(a["emisor_nombre"])
        self.assertEqual(a["estado"], "Clasificado - revisar")

    def test_nombre_contradictorio_no_se_confirma(self):
        a,b = factura("a","F-1"),factura("b","F-2",observacion_visual="emisor_nombre: Otro proveedor")
        consolidar_nombres([a,b])
        self.assertFalse(a["emisor_nombre"])
        self.assertEqual(agrupar_documentos([a,b])[0]["nombre"], "B70571575")

    def test_nombre_verificado_en_otra_factura_y_pedido_no_confirmado(self):
        a=factura("a","F-1",emisor_nombre="POWERTECH MANUFACTURER S.L.",estado="Clasificado",motivo="")
        b=factura("b","F-2",estado_pedidos_bermudez="Pedido no comprobado; revisar referencia propuesta")
        consolidar_nombres([a,b])
        self.assertEqual(b["emisor_nombre"], a["emisor_nombre"])
        self.assertEqual(b["motivo"], "")
        self.assertEqual(estado_documento_informe(b)[0], "Revisar")

    def test_falta_fecha_sigue_pendiente(self):
        a=factura("a","F-1",emisor_nombre="POWERTECH MANUFACTURER S.L.",estado="Clasificado",motivo="")
        b=factura("b","F-2",fecha_documento="",estado="Pendiente",motivo=MOTIVO_NOMBRE+"; Número o fecha sin evidencia")
        consolidar_nombres([a,b])
        self.assertEqual(b["estado"], "Pendiente")
        self.assertEqual(b["motivo"], "Número o fecha sin evidencia")

    def test_rechaza_nif_ausente_o_destinatario_diferente(self):
        for campo,valor in (("emisor_nif",""),("destinatario_nif","B12345678")):
            a,b = factura("a","F-1"),factura("b","F-2")
            a[campo]=b[campo]=valor
            consolidar_nombres([a,b])
            self.assertFalse(a["emisor_nombre"])
