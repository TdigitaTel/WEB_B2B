from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.agent_proxy import BASE, adaptar_html, credencial_interna
from app.operator_permissions import check_operator_path, permissions_for


class DB:
    def __init__(self, acceso=None):
        self.acceso = acceso

    def get(self, *_):
        return self.acceso


def test_el_agente_requiere_permiso_explicito():
    user = SimpleNamespace(role="OPERADOR_TIENDA", id=1, active=True, access_code="RPA")
    assert permissions_for(user, DB())["agents"] is False
    with pytest.raises(HTTPException) as error:
        check_operator_path(user, DB(), BASE, "GET")
    assert error.value.status_code == 403
    acceso = SimpleNamespace(permissions={"agents": True})
    check_operator_path(user, DB(acceso), BASE, "GET")


def test_adapta_solo_rutas_internas_y_conserva_etiquetas_html():
    html = b'''<img src="/foto.png"/><a href="/historial">historial</a><script>fetch('/guardar')</script><a href="https://ejemplo.test/">externo</a>'''
    convertido = adaptar_html(html)
    assert b'<img src="' + BASE.encode() + b'/foto.png"/>' in convertido
    assert b'href="' + BASE.encode() + b'/historial"' in convertido
    assert b"fetch('" + BASE.encode() + b"/guardar')" in convertido
    assert b'href="https://ejemplo.test/"' in convertido
    assert len(credencial_interna("secreto")) == 64
