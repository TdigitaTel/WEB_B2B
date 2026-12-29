from unittest.mock import patch

import pytest
from app.documentos_ia import control_b2b


class ConexionDesactivada:
    def __enter__(self):
        return self
    def __exit__(self, *_):
        pass
    def execute(self, *_):
        return self
    def fetchone(self):
        return (False,)


def test_programacion_desactivada_no_inicia_procesos():
    with patch.object(control_b2b, "conexion", return_value=ConexionDesactivada()), \
         patch.object(control_b2b.subprocess, "Popen") as iniciar:
        assert control_b2b.ejecutar(automatico=True) is False
        iniciar.assert_not_called()


def test_intervalo_y_fecha_invalidos_se_rechazan():
    with pytest.raises(ValueError):
        control_b2b.programar(True, 1)
    with patch.dict("os.environ", {"SHAREPOINT_PUBLICAR": "true"}):
        with pytest.raises(ValueError):
            control_b2b.ejecutar("fecha-invalida")
