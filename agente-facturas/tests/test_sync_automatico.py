from contextlib import nullcontext
from io import BytesIO
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

from app.documentos_ia import servidor_revision as servidor


class TestSyncManual(TestCase):
    def test_guardar_no_inicia_sincronizacion(self):
        fila = {"sha256": "a" * 64, "estado": "Clasificado"}
        payload = urlencode({"token": servidor.TOKEN, "sha": fila["sha256"],
                             "campo": "numero_documento", "valor": "F21"}).encode()
        request = servidor.RevisionHTTP.__new__(servidor.RevisionHTTP)
        request.path = "/guardar"
        request.headers = {"Host": "localhost:8765", "Content-Length": str(len(payload))}
        request.rfile = BytesIO(payload)
        request.solicita_json = lambda: True
        request.responder_json = MagicMock()
        db = MagicMock()
        with patch.object(servidor, "proxy_autorizado", return_value=True), \
             patch.object(servidor, "sincronizacion_habilitada", return_value=True), \
             patch.object(servidor, "preparar_cache", return_value=db), \
             patch.object(servidor, "preparar_revisiones"), \
             patch.object(servidor, "cargar_ronda", return_value=([fila], {})), \
             patch.object(servidor, "registrar_cambios") as guardar, \
             patch.object(servidor, "regenerar"), \
             patch.object(servidor, "solicitar_sincronizacion") as sincronizar, \
             patch("app.documentos_ia.sincronizacion_sharepoint.bloqueo_repositorio", return_value=nullcontext()):
            request.do_POST()
            guardar.assert_called_once()
            sincronizar.assert_not_called()
            self.assertEqual(request.responder_json.call_args.args[0], 200)

    def test_no_crea_una_segunda_sincronizacion_en_curso(self):
        with patch.object(servidor, "SYNC_EN_CURSO", True):
            self.assertFalse(servidor.solicitar_sincronizacion())

    def test_arranque_no_sincroniza_documentos_pendientes(self):
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = (1,)
        with patch.object(servidor, 'SALIDA', __import__('pathlib').Path(__import__('tempfile').gettempdir())), \
             patch.object(servidor, 'preparar_cache', return_value=db), \
             patch.object(servidor, 'preparar_revisiones'), \
             patch.object(servidor, 'preparar_historial'), \
             patch.object(servidor, 'importar_ultima_ronda'), \
             patch.object(servidor, 'regenerar'), \
             patch.object(servidor, 'Thread'), \
             patch.object(servidor, 'ThreadingHTTPServer'), \
             patch.object(servidor, 'solicitar_sincronizacion') as sincronizar, \
             patch.dict('os.environ', {'BU_AGENT_WEB_MODE':'false'}):
            servidor.main()
            sincronizar.assert_not_called()

    def test_informe_no_muestra_aviso_inicial_de_pendientes(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from app.documentos_ia.informes import generar_informe_html
        with TemporaryDirectory() as directorio:
            archivo = generar_informe_html(Path(directorio), [], {
                'sincronizacion_sharepoint': {'coincide': False},
                'cambios_sharepoint_pendientes': 2,
            })
            html = archivo.read_text(encoding='utf-8')
            self.assertNotIn('documentos sin actualizar en SharePoint', html)
            self.assertNotIn('Otros adjuntos en respaldo', html)
            self.assertIn('id="panel-estado-sync" class="panel panel-sync" hidden', html)
            self.assertIn('id="boton-sync"', html)
