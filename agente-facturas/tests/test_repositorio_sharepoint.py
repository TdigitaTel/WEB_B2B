"""Prueba la recepción y archivo primario sin credenciales ni red."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from app.documentos_ia.almacenamiento import sha256
from app.documentos_ia.destinos_sharepoint import REVISION, PROCESADAS
from app.documentos_ia.informes import enlace_sharepoint
from app.documentos_ia.procedencia import BUZONES
from app.documentos_ia.recepcion_outlook import recibir_buzon
from app.documentos_ia.repositorio_sharepoint import resolver_remoto, registrar_objeto_existente
from app.documentos_ia.sharepoint_graph import SharePoint


class TestRepositorioSharePoint(TestCase):

    def test_recibe_adjuntos_en_cola_de_cuenta_inmediatamente(self):
        cuenta = BUZONES[0]
        db, sp = MagicMock(), MagicMock()
        sp.drive, sp.raiz, sp.token = "drive", "root", "token-prueba"
        sp.estados = {REVISION: "revision"}
        mensaje = {"id": "mensaje", "hasAttachments": True, "receivedDateTime": "2026-12-22"}
        adjuntos = [
            {"id": "a", "name": "factura.pdf", "size": 20, "@odata.type": "#microsoft.graph.fileAttachment"},
            {"id": "b", "name": "hoja.xlsx", "size": 20, "@odata.type": "#microsoft.graph.fileAttachment"},
            {"id": "c", "name": "firma.png", "isInline": True, "@odata.type": "#microsoft.graph.fileAttachment"},
        ]
        recibidos = []
        def descargar(url, archivo, cabeceras, limite):
            archivo.write_bytes(b"contenido")
        def subir(db, sp, archivo, buzon, ruta, recuperar_retirados):
            self.assertTrue(archivo.is_file())
            self.assertTrue(recuperar_retirados)
            recibidos.append((buzon, archivo.name))
            return "subido"
        with patch.dict("os.environ", {"MAILBOXES": ",".join(BUZONES)}), \
             patch("app.documentos_ia.recepcion_outlook.paginas_correo", side_effect=[iter([mensaje]), iter(adjuntos)]), \
             patch("app.documentos_ia.recepcion_outlook.descargar_archivo", side_effect=descargar), \
             patch("app.documentos_ia.recepcion_outlook.registrar_entrada", side_effect=subir):
            resumen = recibir_buzon(db, sp, cuenta, 10, 1024)
        self.assertEqual(recibidos, [(cuenta, "factura.pdf"), (cuenta, "hoja.xlsx")])
        self.assertEqual(resumen["subidos"], 2)
        self.assertEqual(resumen["sin_analizar"], 1)
        sp.carpeta_hija.assert_called_once_with("revision", cuenta)
        self.assertTrue(any("INSERT INTO recepcion_outlook" in llamada.args[0]
                            for llamada in db.execute.call_args_list))

    def test_propio_clasificado_se_mueve_sin_eliminar(self):
        with TemporaryDirectory() as carpeta:
            pdf = Path(carpeta) / "factura.pdf"
            pdf.write_bytes(b"factura")
            fila = {"sha256": sha256(pdf), "clasificacion": "factura_propia",
                    "estado": "Clasificado", "estado_detalle": "Detalle corroborado",
                    "archivo_original": "emma/correo/factura.pdf", "fecha_documento": "2026-12-18",
                    "lineas_materiales": [{"referencia_material": "R1", "cantidad": "1", "estado_linea": "Corroborada"}]}
            db, sp = MagicMock(), MagicMock()
            sp.drive, sp.raiz = "drive", "root"
            sp.estados = {REVISION: "revision", PROCESADAS: "procesadas"}
            sp.estado_de_item.return_value = REVISION
            sp.carpeta_hija.return_value = "propios"
            sp.hijos.return_value = []
            sp.huella_remota.return_value = fila["sha256"]
            item = {"id": "pdf", "name": "original.pdf", "file": {}, "parentReference": {"id": "emma"}}
            sp.obtener.return_value = dict(item, parentReference={"id": "propios"})
            resolver_remoto(db, sp, fila, item, pdf, BUZONES[0])
            sp.carpeta_hija.assert_any_call("procesadas", "2026")
            sp.carpeta_hija.assert_any_call("propios", "12. Diciembre")
            sp.carpeta_hija.assert_any_call("propios", "2026-12-18")
            sp.trasladar_pdf.assert_called_once()
            sp.retirar_pdf.assert_not_called()
            sp.subir.assert_not_called()

    def test_pendiente_permanece_en_cuenta(self):
        with TemporaryDirectory() as carpeta:
            pdf = Path(carpeta) / "pendiente.pdf"
            pdf.write_bytes(b"sin identificar")
            fila = {"sha256": sha256(pdf), "estado": "Pendiente", "clasificacion": "pendiente"}
            db, sp = MagicMock(), MagicMock()
            sp.estado_de_item.return_value = REVISION
            item = {"id": "pendiente"}
            self.assertIs(resolver_remoto(db, sp, fila, item, pdf, BUZONES[1]), item)
            sp.trasladar_pdf.assert_not_called()
            sp.retirar_pdf.assert_not_called()

    def test_vinculo_corporativo_no_url_temporal(self):
        url = "https://bermudezulloa.sharepoint.com/sites/Administracion/Documentos%20compartidos/F.pdf"
        self.assertEqual(enlace_sharepoint(url), url)
        self.assertEqual(enlace_sharepoint("https://otro.example/file?secret=token"), "")
        self.assertEqual(enlace_sharepoint("javascript:alert(1)"), "")

    def test_descarga_sharepoint_no_pasa_token(self):
        sp = SharePoint.__new__(SharePoint)
        item = {"id": "pdf", "file": {}, "@microsoft.graph.downloadUrl": "https://temp.example/file"}
        with patch("app.documentos_ia.sharepoint_graph.descargar_archivo") as descargar:
            sp.descargar(item, Path("temporal.pdf"))
        descargar.assert_called_once_with("https://temp.example/file", Path("temporal.pdf"))

    def test_recupera_una_vez_y_conserva_dos_buzones(self):
        from app.documentos_ia.repositorio_sharepoint import recuperar_pdf
        import hashlib
        contenido = b"contenido del PDF"
        huella = hashlib.sha256(contenido).hexdigest()
        db, sp = MagicMock(), MagicMock()
        sp.drive, sp.raiz = "drive", "root"
        sp.estados = {REVISION: "revision"}
        sp.carpeta_hija.return_value = "buzon"
        sp.hijos.return_value = []
        sp.obtener.return_value = {"id": "id", "file": {}, "name": "F.pdf"}
        sp.estado_de_item.return_value = REVISION
        def consulta(sql, params=()):
            resultado = MagicMock()
            if "FROM cola_sharepoint WHERE" in sql:
                resultado.fetchall.return_value = [(huella, "id", BUZONES[0])]
            elif "FROM publicaciones_sharepoint WHERE" in sql:
                resultado.fetchall.return_value = []
            elif "FROM fuentes_cola_sharepoint" in sql:
                resultado.fetchall.return_value = [(huella, b, "correo/F.pdf") for b in BUZONES]
            elif "to_regclass" in sql:
                resultado.fetchone.return_value = (None,)
            return resultado
        def descarga(item, archivo):
            archivo.write_bytes(contenido)
        db.execute.side_effect = consulta
        sp.descargar.side_effect = descarga
        with TemporaryDirectory() as carpeta:
            entrada, objetos = recuperar_pdf(db, sp, Path(carpeta))
            self.assertIn(huella, objetos)
            rutas = list(entrada.rglob("*.pdf"))
            self.assertEqual(len(rutas), 2)
            self.assertEqual(rutas[0].stat().st_ino, rutas[1].stat().st_ino)
            self.assertEqual(sha256(rutas[0]), huella)
            sp.descargar.assert_called_once()
