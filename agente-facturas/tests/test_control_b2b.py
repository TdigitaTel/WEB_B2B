from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from app.documentos_ia import control_b2b


def test_programacion_desactivada_no_inicia_procesos():
    db = MagicMock()
    db.execute.return_value.fetchone.return_value = None
    conexion = MagicMock()
    conexion.__enter__.return_value = db
    with patch.dict("os.environ", {"SHAREPOINT_PUBLICAR": "true"}), \
         patch.object(control_b2b, "conexion", return_value=conexion), \
         patch.object(control_b2b, "_proceso", None), \
         patch.object(control_b2b.subprocess, "Popen") as iniciar:
        assert control_b2b.ejecutar(automatico=True) is False
        iniciar.assert_not_called()


def test_valida_intervalo_y_rango():
    with pytest.raises(ValueError):
        control_b2b.programar(True, 1, "2026-12-01", "2026-12-31")
    with pytest.raises(ValueError):
        control_b2b.programar(True, 60)
    with pytest.raises(ValueError):
        control_b2b.validar_fechas("2026-12-31", "2026-12-01")
    with pytest.raises(ValueError):
        control_b2b.validar_fechas("2026-12-01", None)
    assert control_b2b.validar_fechas("2026-12-01", "2026-12-31") == (date(2026, 12, 1), date(2026, 12, 31))


def test_programacion_ejecuta_el_rango_guardado():
    db = MagicMock()
    db.execute.return_value.fetchone.return_value = (date(2026, 12, 1), date(2026, 12, 31))
    conexion = MagicMock()
    conexion.__enter__.return_value = db
    with patch.dict("os.environ", {"SHAREPOINT_PUBLICAR": "true"}), \
         patch.object(control_b2b, "conexion", return_value=conexion), \
         patch.object(control_b2b, "_proceso", None), \
         patch.object(control_b2b, "Path"), \
         patch.object(control_b2b.threading, "Thread"), \
         patch.object(control_b2b.subprocess, "Popen") as iniciar:
        assert control_b2b.ejecutar(automatico=True) is True
        argumentos = iniciar.call_args.args[0]
        assert argumentos[-4:] == ["--fecha", "2026-12-01", "--hasta", "2026-12-31"]


def test_guardar_programacion_conserva_el_rango():
    db = MagicMock()
    conexion = MagicMock()
    conexion.__enter__.return_value = db
    with patch.object(control_b2b, "conexion", return_value=conexion), \
         patch.object(control_b2b, "estado", return_value={"activa": True}):
        assert control_b2b.programar(True, 60, "2026-12-01", "2026-12-31") == {"activa": True}
    assert db.execute.call_args.args[1] == (True, 60, date(2026, 12, 1), date(2026, 12, 31))


def test_ejecucion_manual_sin_fechas_usa_opcion_predeterminada():
    db = MagicMock()
    conexion = MagicMock()
    conexion.__enter__.return_value = db
    with patch.dict("os.environ", {"SHAREPOINT_PUBLICAR": "true"}), \
         patch.object(control_b2b, "conexion", return_value=conexion), \
         patch.object(control_b2b, "_proceso", None), \
         patch.object(control_b2b, "Path"), \
         patch.object(control_b2b.threading, "Thread"), \
         patch.object(control_b2b.subprocess, "Popen") as iniciar:
        assert control_b2b.ejecutar() is True
        assert "--fecha" not in iniciar.call_args.args[0]
        assert "--hasta" not in iniciar.call_args.args[0]


def test_cada_ejecucion_empieza_registro_nuevo_y_conserva_el_anterior(tmp_path):
    actual = tmp_path / 'ejecucion-agente.log'
    actual.write_text('Registro anterior', encoding='utf-8')
    assert control_b2b.preparar_registro(tmp_path) == actual
    assert not actual.exists()
    historicos = list((tmp_path / 'historial_registros').glob('*.log'))
    assert len(historicos) == 1
    assert historicos[0].read_text(encoding='utf-8') == 'Registro anterior'
    actual.write_text('Registro nuevo', encoding='utf-8')
    control_b2b.preparar_registro(tmp_path)
    assert sorted(p.read_text(encoding='utf-8') for p in (tmp_path / 'historial_registros').glob('*.log')) == ['Registro anterior', 'Registro nuevo']
