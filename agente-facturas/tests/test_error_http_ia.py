from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from app.documentos_ia.extraccion_ia import ErrorAPI, solicitar_json_openai


def test_se_conserva_el_codigo_http_sin_publicar_la_clave():
    fallo = HTTPError('https://api.openai.com/v1/responses', 401, 'Unauthorized', {}, None)
    with patch('urllib.request.urlopen', side_effect=fallo):
        with pytest.raises(ErrorAPI) as error:
            solicitar_json_openai({}, 'clave-privada-de-prueba')
    assert error.value.estado == 401
    assert error.value.detener is True
    assert 'clave-privada-de-prueba' not in str(error.value)
