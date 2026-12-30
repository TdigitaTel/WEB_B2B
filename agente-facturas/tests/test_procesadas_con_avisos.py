from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_versiones_documento import factura
from app.documentos_ia.destinos_sharepoint import PROCESADAS, REVISION, estado_y_carpeta
from app.documentos_ia.informes import generar_informe_html


class ProcesadasConAvisos(TestCase):
    def test_aviso_visible_y_documento_procesado(self):
        fila = factura(estado="Clasificado - revisar", motivo="Nombre del destinatario no corroborado")
        self.assertEqual(estado_y_carpeta(fila)[2], PROCESADAS)
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), [fila], {}).read_text()
        self.assertIn('data-estado="Clasificado"', html)
        self.assertIn("Por corroborar", html)

    def test_importes_o_detalle_incompletos_siguen_pendientes(self):
        base = dict(estado="Clasificado - revisar", motivo="Nombre del destinatario no corroborado")
        for cambio in (dict(destinatario_nombre=""), dict(validacion_importes="Importes incompletos"),
                       dict(lineas_materiales=[]), dict(tabla_completa_detalle=False),
                       dict(lineas_materiales=[dict(referencia_material="R1", cantidad="")])):
            self.assertEqual(estado_y_carpeta(factura(**(base | cambio)))[2], REVISION)

    def test_error_de_ia_no_se_marca_procesado(self):
        fila = factura(estado="Clasificado - revisar", origen_analisis="Error API visual")
        self.assertNotEqual(estado_y_carpeta(fila)[2], PROCESADAS)
