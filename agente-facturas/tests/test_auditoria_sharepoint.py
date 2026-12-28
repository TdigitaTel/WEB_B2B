"""Contraste de ubicación física y PostgreSQL sin conexión a SharePoint."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from cache_pruebas import preparar_cache_pruebas
from test_versiones_documento import factura
from app.documentos_ia import auditoria_sharepoint as audit
from app.documentos_ia.catalogo_proveedores import completar_nif_proveedor, INCIDENCIA_NIF
from app.documentos_ia.destinos_sharepoint import DUPLICADAS, NO_IDENTIFICADAS, REVISION, PROCESADAS
from app.documentos_ia.revisiones import aplicar_revisiones, preparar_revisiones


class TestCatalogoGebo(TestCase):
    def fila(self, **kw):
        return factura(emisor_nombre="GEBO IBÉRICA S.A.U.", emisor_nif="",
            estado="Clasificado - revisar", motivo=INCIDENCIA_NIF, **kw)

    def test_completa_nif_y_conserva_datos_originales(self):
        original = self.fila()
        with TemporaryDirectory() as carpeta:
            db = preparar_cache_pruebas(Path(carpeta)/"estado.sqlite3")
            preparar_revisiones(db)
            fila = aplicar_revisiones(db, [original])[0]
            db.close()
        self.assertEqual(fila["emisor_nif"], "A58426255")
        self.assertEqual(fila["cif_proveedor"], "A58426255")
        self.assertIn("Catálogo fiscal", fila["origen_nif_emisor"])
        self.assertEqual(fila["estado"], "Clasificado")
        self.assertEqual(original["emisor_nif"], "")

    def test_no_inventa_nif_si_no_es_el_emisor(self):
        casos = [
            self.fila(destinatario_nif="B12345678"),
            dict(self.fila(), emisor_nombre="GEBO OTRA EMPRESA S.L."),
            dict(self.fila(), emisor_nif="A12345678"),
            self.fila(observacion_visual="emisor_nif: A12345678"),
            dict(self.fila(), clasificacion="factura_propia"),
        ]
        for fila in casos:
            previo = fila.get("emisor_nif")
            self.assertFalse(completar_nif_proveedor(fila))
            self.assertEqual(fila.get("emisor_nif"), previo)

    def test_no_elimina_otros_motivos(self):
        fila = self.fila()
        fila["motivo"] += "; Importes incompletos"
        self.assertTrue(completar_nif_proveedor(fila))
        self.assertEqual(fila["motivo"], "Importes incompletos")
        self.assertEqual(fila["estado"], "Clasificado - revisar")


class TestAuditoria(TestCase):
    def sp(self):
        sp = MagicMock()
        sp.estados = {REVISION: "r", DUPLICADAS: "d", NO_IDENTIFICADAS: "n"}
        sp.drive, sp.raiz = "drive", "root"
        sp.url = ""
        sp.obtener.return_value = {}
        # Una copia física en duplicadas, una en revisión y una sin registro.
        sp.hijos.side_effect = lambda id: {
            "r": [{"id": "buzon", "name": "emma", "folder": {}}],
            "buzon": [{"id": "p", "name": "Pendiente.pdf", "file": {}}],
            "d": [{"id": "c", "name": "Copia.pdf", "file": {}}],
            "n": [{"id": "sin-registro", "name": "Desconocido.pdf", "file": {}}],
        }[id]
        return sp

    def test_listado_real_no_confia_en_postgresql(self):
        sp = self.sp()
        resultados = audit.verificar_publicacion_fisica(
            sp, {"a": ({"id": "c"}, None, ""), "b": ({"id": "p"}, None, ""),
                 "c": ({"id": "ausente"}, None, "")},
            estados := {"a": DUPLICADAS, "b": NO_IDENTIFICADAS, "c": DUPLICADAS},
            imprimir=lambda _: None)
        self.assertEqual(resultados["pdf_por_carpeta"][DUPLICADAS], 1)
        self.assertEqual(estados["a"], DUPLICADAS)
        self.assertEqual(estados["b"], REVISION)
        self.assertEqual(estados["c"], "Sin verificar")
        self.assertEqual(resultados["incidencias"], 2)
        sp.trasladar_pdf.assert_not_called()
        sp.retirar_pdf.assert_not_called()

    def test_auditoria_enumera_subcarpetas_y_detecta_huerfanos(self):
        sp = self.sp()
        fila = factura("a", estado_sharepoint=DUPLICADAS)
        otra = factura("b", estado_sharepoint=DUPLICADAS)
        mensajes = []
        with patch.object(audit, "cargar_ronda", return_value=([fila, otra], {})), \
             patch.object(audit, "aplicar_revisiones", side_effect=lambda db, f: f), \
             patch.object(audit, "objetos_registrados", return_value={
                 fila["sha256"]: ("c", ""), otra["sha256"]: ("inexistente", "")}):
            resultado = audit.auditar_carpetas(MagicMock(), sp, imprimir=mensajes.append)
        self.assertEqual(resultado["carpetas"][REVISION]["pdf"], 1)
        self.assertEqual(resultado["carpetas"][DUPLICADAS]["pdf"], 1)
        self.assertEqual(resultado["sin_registro"], 2)
        self.assertEqual(resultado["descuadres"], 2)  # carpeta previa errónea y documento ausente
        self.assertTrue(any("no aparece" in m for m in mensajes))
        sp.descargar.assert_not_called()
        sp.trasladar_pdf.assert_not_called()
