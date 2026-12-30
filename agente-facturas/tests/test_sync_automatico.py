from contextlib import nullcontext
from io import BytesIO
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

from app.documentos_ia import servidor_revision as servidor


class TestSyncAutomatico(TestCase):
    def test_guardar_solicita_sincronizacion_sin_esperar_graph(self):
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
            sincronizar.assert_called_once()
            self.assertEqual(request.responder_json.call_args.args[0], 200)

    def test_guardado_durante_sync_encola_otra_pasada(self):
        with patch.object(servidor, "SYNC_EN_CURSO", True), patch.object(servidor, "SYNC_REPETIR", False):
            self.assertFalse(servidor.solicitar_sincronizacion())
            self.assertTrue(servidor.SYNC_REPETIR)

    def test_al_terminar_se_inicia_la_pasada_pendiente(self):
        db = MagicMock()
        with patch.object(servidor, "SYNC_EN_CURSO", True), patch.object(servidor, "SYNC_REPETIR", True), \
             patch.object(servidor, "preparar_cache", return_value=db), \
             patch.object(servidor, "preparar_revisiones"), patch.object(servidor, "regenerar"), \
             patch.object(servidor, "sincronizar_editor", return_value={"coincide": True}), \
             patch.object(servidor, "solicitar_sincronizacion") as solicitar, \
             patch("app.documentos_ia.sincronizacion_sharepoint.bloqueo_repositorio", return_value=nullcontext()):
            servidor.trabajador_sincronizacion()
            solicitar.assert_called_once()
            self.assertFalse(servidor.SYNC_REPETIR)
