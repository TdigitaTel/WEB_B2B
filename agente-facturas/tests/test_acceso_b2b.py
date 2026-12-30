"""El editor en modo B2B exige una credencial interna en cada petición."""
import hashlib
from unittest.mock import patch
from app.documentos_ia.servidor_revision import proxy_autorizado


def test_el_editor_local_conserva_su_modo_original():
    with patch.dict("os.environ", {"BU_AGENT_WEB_MODE": "false"}, clear=True):
        assert proxy_autorizado({})


def test_el_editor_web_exige_la_credencial_correcta():
    entorno = {"BU_AGENT_WEB_MODE": "true", "JWT_SECRET": "secreto-de-prueba"}
    token = hashlib.sha256(b"bu-agente-facturas-v1:secreto-de-prueba").hexdigest()
    with patch.dict("os.environ", entorno, clear=True):
        assert not proxy_autorizado({})
        assert not proxy_autorizado({"X-BU-Agent-Token": "incorrecto"})
        assert proxy_autorizado({"X-BU-Agent-Token": token})


def test_el_editor_web_no_acepta_clave_ausente_o_predeterminada():
    for secreto in ("", "desarrollo_local_cambiar"):
        with patch.dict("os.environ", {"BU_AGENT_WEB_MODE": "true", "JWT_SECRET": secreto}, clear=True):
            assert not proxy_autorizado({"X-BU-Agent-Token": ""})
