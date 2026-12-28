"""Pruebas de filtro diario, omisión anticipada e índice de SharePoint."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from app.documentos_ia.cola_sharepoint import IndiceRecepcion
from app.documentos_ia.destinos_sharepoint import REVISION
from app.documentos_ia.procedencia import BUZONES
from app.documentos_ia.recepcion_outlook import intervalo_dia, recibir_buzon, ya_recibido
from app.documentos_ia.sharepoint_graph import SharePoint, ErrorGraph


class TestRecepcionAyer(TestCase):

    def test_fecha_y_horario_invierno(self):
        self.assertEqual(intervalo_dia("2026-12-21"),
            ("2026-12-21", "2026-12-20T23:00:00Z", "2026-12-21T23:00:00Z"))

    def test_dia_de_cambio_de_hora(self):
        self.assertEqual(intervalo_dia("2026-03-29"),
            ("2026-03-29", "2026-03-28T23:00:00Z", "2026-03-29T22:00:00Z"))

    def test_filtro_ayer_y_todo_el_dia_sin_limite(self):
        db, sp, indice = MagicMock(), MagicMock(), MagicMock()
        sp.drive, sp.raiz, sp.token = "drive", "root", "token"
        db.execute.return_value.fetchone.return_value = ("recibido", "id-canonico", None, None)
        mensajes = [
            {"id": "hoy", "hasAttachments": True, "receivedDateTime": "2026-12-21T23:00:00Z"},
            {"id": "ayer", "hasAttachments": True, "receivedDateTime": "2026-12-21T12:00:00Z"},
            {"id": "antiguo", "hasAttachments": True, "receivedDateTime": "2026-12-20T22:59:59Z"},
        ]
        # Comprueba que no hay tope de 100 si no se solicita un límite.
        mensajes += [{"id": str(i), "hasAttachments": False, "receivedDateTime": "2026-12-21T00:00:00Z"} for i in range(101)]
        adjunto = {"id": "a", "name": "F.pdf", "size": 20, "@odata.type": "#microsoft.graph.fileAttachment"}
        with patch.dict("os.environ", {"MAILBOXES": ",".join(BUZONES)}), \
             patch("app.documentos_ia.recepcion_outlook.paginas_correo", side_effect=[iter(mensajes), iter([adjunto])]) as paginas, \
             patch("app.documentos_ia.recepcion_outlook.descargar_archivo") as descargar:
            resumen = recibir_buzon(db, sp, BUZONES[0], None, 1024,
                                     "2026-12-20T23:00:00Z", "2026-12-21T23:00:00Z", indice)
        consulta = parse_qs(urlsplit(paginas.call_args_list[0].args[1]).query)
        self.assertEqual(consulta["$filter"], ["receivedDateTime ge 2026-12-20T23:00:00Z and receivedDateTime lt 2026-12-21T23:00:00Z"])
        self.assertEqual(resumen["correos"], 102)
        self.assertEqual(resumen["ya_recibidos"], 1)
        descargar.assert_not_called()
        indice.verificar.assert_called_once_with("id-canonico")

    def test_pendiente_desaparecido_se_puede_recuperar(self):
        db, sp, indice = MagicMock(), MagicMock(), MagicMock()
        sp.drive, sp.raiz = "drive", "root"
        db.execute.return_value.fetchone.return_value = ("recibido", None, "pendiente", "pendiente")
        indice.verificar.side_effect = ErrorGraph(404, "GET")
        self.assertIsNone(ya_recibido(db, sp, BUZONES[0], {"id":"m"}, {"id":"a"}, indice))
        db.execute.return_value.fetchone.return_value = ("recibido", "publicado", None, None)
        with self.assertRaises(ErrorGraph):
            ya_recibido(db, sp, BUZONES[0], {"id":"m"}, {"id":"a"}, indice)

    def test_indice_enumera_carpetas_una_vez(self):
        sp = MagicMock()
        a, b = "a"*64, "b"*64
        existente = {"id": "id-a", "name": "F - " + a + ".pdf", "file": {}}
        sp.hijos.side_effect = [[existente], []]
        indice = IndiceRecepcion(sp, {BUZONES[0]: "emma", BUZONES[1]: "admin"})
        self.assertEqual(indice.buscar(a), [(BUZONES[0], existente)])
        self.assertEqual(indice.buscar(b), [])
        nuevo = {"id": "id-b", "name": "G - " + b + ".pdf", "file": {}}
        indice.agregar(b, BUZONES[1], nuevo)
        self.assertEqual(indice.buscar(b), [(BUZONES[1], nuevo)])
        self.assertEqual(sp.hijos.call_count, 2)

    def test_carga_directa_no_sobrescribe(self):
        sp = SharePoint.__new__(SharePoint)
        sp.base, sp.token = "/drives/drive", "token"
        with TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / "F.pdf"
            archivo.write_bytes(b"pdf")
            with patch("app.documentos_ia.sharepoint_graph.solicitar", return_value={"id":"objeto"}) as solicitud:
                self.assertEqual(sp.subir_rapido("padre", "F.pdf", archivo), {"id":"objeto"})
        args, kwargs = solicitud.call_args
        self.assertEqual(args[1], "PUT")
        self.assertEqual(parse_qs(urlsplit(args[0]).query)["@microsoft.graph.conflictBehavior"], ["fail"])
        self.assertEqual(args[3]["If-None-Match"], "*")
        self.assertEqual(kwargs["timeout"], 45)
