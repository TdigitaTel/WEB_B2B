"""Prueba las exclusiones antes de listar adjuntos o recuperar PDF históricos."""
from unittest import TestCase
from unittest.mock import MagicMock, patch
from tempfile import TemporaryDirectory
from pathlib import Path

from app.documentos_ia import filtro_asuntos, recepcion_outlook, repositorio_sharepoint
from app.documentos_ia.procedencia import BUZONES
from app.documentos_ia.destinos_sharepoint import REVISION


class TestFiltroAsuntos(TestCase):
    def test_frases_sin_tildes_y_mayusculas(self):
        with patch.dict("os.environ", {"EXCLUIR_ASUNTOS": "Nóminas; información  clasificada; ;"}):
            reglas = filtro_asuntos.asuntos_excluidos()
        self.assertFalse(filtro_asuntos.asunto_permitido("Re: NOMINAS diciembre", reglas))
        self.assertFalse(filtro_asuntos.asunto_permitido("Información clasificada", reglas))
        self.assertFalse(filtro_asuntos.asunto_permitido(None, reglas))
        self.assertTrue(filtro_asuntos.asunto_permitido("Factura 2026", reglas))
        self.assertTrue(filtro_asuntos.asunto_permitido(None, ()))

    def test_recepcion_omite_antes_de_listar_adjuntos(self):
        sp, db = MagicMock(), MagicMock()
        # BU SQL test
        db.execute.return_value.fetchall.return_value=[('1','privada','literal','nominas','nominas',1,1)]
        sp.token = "ficticio"
        mensajes = [{"id": "m1", "subject": "RV: NÓMINAS", "hasAttachments": True},
                    {"id": "m2", "hasAttachments": True},
                    {"id": "m3", "subject": "Factura", "hasAttachments": False}]
        with patch.dict("os.environ", {"MAILBOXES": ",".join(BUZONES), "EXCLUIR_ASUNTOS": "nominas"}), \
             patch.object(recepcion_outlook, "paginas_correo", return_value=iter(mensajes)) as paginas, \
             patch.object(recepcion_outlook, "descargar_archivo") as descargar, \
             patch.object(recepcion_outlook, "registrar_entrada") as subir:
            resumen = recepcion_outlook.recibir_buzon(db, sp, BUZONES[0], None, 1024, indice=MagicMock())
        paginas.assert_called_once()
        descargar.assert_not_called()
        subir.assert_not_called()
        self.assertEqual(resumen["correos_excluidos_asunto"], 2)

    def test_historicos_bloquea_origen_confidencial_e_indisponible(self):
        db, sp = MagicMock(), MagicMock()
        sp.drive, sp.raiz = "drive", "root"
        db.execute.return_value.fetchall.return_value = [
            ("a", BUZONES[0], "1", "Factura"),
            ("a", BUZONES[1], "2", "Confidencial"),
            ("b", BUZONES[0], "3", None),
            ("c", BUZONES[0], "3", None),
            ("d", BUZONES[0], "4", None),
            ("e", BUZONES[0], "5", "Factura permitida"),
        ]
        with patch.object(filtro_asuntos, "consultar_asunto", side_effect=["Factura", None]) as consultar:
            resultado = filtro_asuntos.huellas_autorizadas(db, sp, ("confidencial",))
        self.assertEqual(resultado, {"b", "c", "e"})
        self.assertEqual(consultar.call_count, 2)

    def test_sharepoint_no_descarga_si_no_hay_origen_autorizado(self):
        db, sp = MagicMock(), MagicMock()
        sp.drive, sp.raiz = "drive", "root"
        sp.estados = {REVISION: "revision"}
        sp.hijos.return_value = [{"id": "manual", "name": "manual.pdf", "file": {}}]
        db.execute.return_value.fetchall.return_value = []
        db.execute.return_value.fetchone.return_value = (None,)
        with TemporaryDirectory() as carpeta, \
             patch.object(repositorio_sharepoint, "objetos_registrados",
                          return_value={"a": ("id-protegido", BUZONES[0])}), \
             patch.object(repositorio_sharepoint, "asuntos_excluidos", return_value=("confidencial",)), \
             patch.object(repositorio_sharepoint, "huellas_autorizadas", return_value=set()):
            entrada, objetos = repositorio_sharepoint.recuperar_pdf(db, sp, Path(carpeta))
            self.assertFalse(list(entrada.rglob("*.pdf")))
            self.assertFalse(objetos)
        sp.descargar.assert_not_called()
        sp.obtener.assert_not_called()
