"""Pruebas sin acceso a Microsoft 365 de las utilidades de exportación."""
from pathlib import Path
from app.export_attachments import nombre_seguro, ruta_disponible, primeros_mensajes


def test_nombre_seguro_no_acepta_rutas():
    assert nombre_seguro('../../factura.pdf') == 'factura.pdf'
    assert nombre_seguro('C:\\temp\\factura.pdf') == 'factura.pdf'


def test_ruta_disponible_no_sobrescribe(tmp_path):
    (tmp_path / 'factura.pdf').write_bytes(b'x')
    assert ruta_disponible(tmp_path, 'factura.pdf') == tmp_path / 'factura_2.pdf'


def test_primeros_mensajes_respetan_limite():
    class GraphFalso:
        def pages(self, path):
            assert 'inbox/messages' in path
            yield from ({'id': str(n)} for n in range(120))
    assert len(list(primeros_mensajes(GraphFalso(), 'ejemplo@empresa.es', 100))) == 100
