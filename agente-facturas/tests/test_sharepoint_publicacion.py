"""Pruebas de publicación con Graph simulado: no accede a Microsoft 365."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from app.documentos_ia.almacenamiento import sha256
from app.documentos_ia.publicar_sharepoint import datos_publicables, publicar_documento
from app.documentos_ia.destinos_sharepoint import DestinoDocumento, PROCESADAS, REVISION, NO_IDENTIFICADAS, DUPLICADAS, CARPETAS_ESTADO
from app.documentos_ia.sharepoint_graph import SharePoint, ErrorGraph


class TestSharePoint(TestCase):
    def test_solo_recibidos_con_pdf_valido_y_sin_incidencias(self):
        with TemporaryDirectory() as carpeta:
            salida = Path(carpeta)
            archivo = salida / "01. Facturas proveedores" / "F-1.pdf"
            archivo.parent.mkdir()
            archivo.write_bytes(b"PDF de prueba")
            fila = dict(clasificacion="factura_proveedor", estado="Clasificado",
                       emisor_nif="B12345678", emisor_nombre="Proveedor SA",
                       destinatario_nif="B15794092", destinatario_nombre="Bermúdez Ulloa", fecha_documento="2026-12-18",
                       numero_documento="F-1", estado_detalle="Detalle corroborado",
                       base_imponible="100", iva="21", importe_total="121", validacion_importes="Cuadra", tabla_completa_detalle=True,
                       lineas_materiales=[{"referencia_material":"R1", "cantidad":"1", "estado_linea":"Corroborada"}], sha256=sha256(archivo),
                       ruta_destino=str(archivo.relative_to(salida)))
            datos = datos_publicables(fila, salida)
            self.assertEqual(datos.estado, PROCESADAS)
            self.assertEqual((datos.nif, datos.proveedor, datos.tipo, datos.anio, datos.fichero),
                             ("B12345678", "Proveedor SA - B12345678", "01. Facturas", "2026", "F-1_2026-12-18.pdf"))
            self.assertEqual(datos_publicables(dict(fila, estado="Clasificado - revisar", importe_total=""), salida).estado, REVISION)
            self.assertEqual(datos_publicables(dict(fila, emisor_nif="", estado="Pendiente"), salida).estado, NO_IDENTIFICADAS)
            self.assertEqual(datos_publicables(dict(fila, numero_documento="", fecha_documento="", estado="Pendiente"), salida).estado, REVISION)
            self.assertIsNone(datos_publicables(dict(fila, clasificacion="pendiente", tipo_documento="desconocido"), salida))
            for cambio in ({"clasificacion": "factura_propia"},
                           {"destinatario_nif": "B00000000"},
                           {"estado": "Duplicado contenido"}):
                self.assertIsNone(datos_publicables(dict(fila, **cambio), salida))
            with self.assertRaises(ValueError):
                datos_publicables(dict(fila, ruta_destino="../F-1.pdf"), salida)
            archivo.write_bytes(b"Contenido alterado")
            with self.assertRaises(ValueError):
                datos_publicables(fila, salida)

    def test_resuelve_biblioteca_por_url_no_por_alias(self):
        sp = SharePoint.__new__(SharePoint)
        sp.sitio = "tenant.sharepoint.com,abc,def"
        sp.biblioteca = "Documentos compartidos"
        sp.carpeta = "03. Facturas Proveedores"
        sp.graph = MagicMock(side_effect=[
            {"webUrl": "https://tenant.sharepoint.com/sites/Admin"},
            {"id": "root", "folder": {}, "webUrl": "https://tenant.sharepoint.com/carpeta"}
        ])
        sp.listar = MagicMock(return_value=iter([
            {"id": "wrong", "name": "Otra biblioteca", "webUrl": "https://tenant.sharepoint.com/otra"},
            {"id": "drive", "name": "Documentos",
             "webUrl": "https://tenant.sharepoint.com/sites/Admin/Documentos%20compartidos"}
        ]))
        sp.conectar()
        self.assertEqual(sp.drive, "drive")
        self.assertEqual(sp.raiz, "root")
        self.assertIn("/root:/03.%20Facturas%20Proveedores", sp.graph.call_args.args[0])

    def test_subida_fail_sin_token_en_url_preauth(self):
        sp = SharePoint.__new__(SharePoint)
        sp.base = "/drives/drive"
        sp.graph = MagicMock(return_value={"uploadUrl": "https://upload.example/session"})
        with TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / "F.pdf"
            archivo.write_bytes(b"pdf")
            with patch("app.documentos_ia.sharepoint_graph.solicitar",
                       return_value={"id": "archivo"}) as solicitud:
                self.assertEqual(sp.subir("padre", "F.pdf", archivo), {"id": "archivo"})
            self.assertEqual(sp.graph.call_args.args[2]["item"]["@microsoft.graph.conflictBehavior"], "fail")
            cabeceras = solicitud.call_args.args[3]
            self.assertNotIn("Authorization", cabeceras)
            self.assertEqual(cabeceras["Content-Range"], "bytes 0-2/3")

    def test_deduplicacion_global_y_conflicto(self):
        datos = DestinoDocumento("a"*64, Path("F.pdf"), PROCESADAS, "B12345678", "Proveedor - B12345678",
                                 "01. Facturas", "2026", "F_2026-12-18.pdf")
        db = MagicMock()
        sp = MagicMock()
        sp.drive, sp.raiz = "drive", "root"
        sp.estados = {PROCESADAS: "procesadas"}
        sp.buscar_proveedor.return_value = None
        sp.estado_de_item.return_value = PROCESADAS
        db.execute.return_value.fetchone.return_value = ("remoto",)
        sp.obtener.return_value = {"id": "remoto"}
        sp.huella_remota.return_value = datos.huella
        self.assertEqual(publicar_documento(db, sp, datos), "existente")
        sp.subir.assert_not_called()
        # El mismo nombre con distinto contenido no se sobrescribe.
        db.execute.return_value.fetchone.return_value = None
        sp.hijos.return_value = [{"id": "otro", "name": "F_2026-12-18.pdf"}]
        sp.huella_remota.return_value = "b"*64
        with self.assertRaises(ValueError):
            publicar_documento(db, sp, datos)
        sp.subir.assert_not_called()
        # Si el archivo remoto ya coincide, registra la publicación y reutiliza.
        sp.huella_remota.return_value = datos.huella
        self.assertEqual(publicar_documento(db, sp, datos), "existente")
        sp.subir.assert_not_called()
        # Nuevo PDF: la subida se hace una sola vez y se registra su ID.
        sp.hijos.return_value = []
        sp.subir.return_value = {"id": "nuevo"}
        self.assertEqual(publicar_documento(db, sp, datos), "subido")
        sp.subir.assert_called_once()

    def test_reutiliza_carpeta_por_nif(self):
        sp = SharePoint.__new__(SharePoint)
        sp.raiz = "root"
        sp.hijos = MagicMock(return_value=[{"id": "P", "name": "Nombre anterior - B12345678", "folder": {}}])
        sp.carpeta_hija = MagicMock()
        self.assertEqual(sp.carpeta_proveedor("procesadas", "B12345678", "Nombre nuevo - B12345678"), "P")
        sp.carpeta_hija.assert_not_called()

    def test_exige_carpetas_de_estado_existentes(self):
        sp = SharePoint.__new__(SharePoint)
        sp.raiz = "root"
        sp.hijos = MagicMock(return_value=[{"id": str(i), "name": n, "folder": {}}
                                           for i, n in enumerate(CARPETAS_ESTADO)])
        sp.graph = MagicMock()
        sp.resolver_estados(CARPETAS_ESTADO)
        self.assertEqual(sp.estados[PROCESADAS], "0")
        sp.graph.assert_not_called()
        sp.hijos.return_value.pop()
        with self.assertRaisesRegex(ValueError, "04. No identificadas"):
            sp.resolver_estados(CARPETAS_ESTADO)

    def test_promocion_revision_sin_duplicar_ni_degradar(self):
        from dataclasses import replace
        datos = DestinoDocumento("b"*64, Path("F.pdf"), PROCESADAS, "B12345678",
                                 "Proveedor - B12345678", "01. Facturas", "2026", "F_2026-12-18.pdf")
        db, sp = MagicMock(), MagicMock()
        sp.drive, sp.raiz = "drive", "root"
        sp.estados = {PROCESADAS: "procesadas", REVISION: "revision"}
        db.execute.return_value.fetchone.return_value = ("remoto",)
        sp.obtener.return_value = {"id": "remoto", "eTag": "v1", "file": {}}
        sp.huella_remota.return_value = datos.huella
        sp.estado_de_item.return_value = REVISION
        sp.hijos.return_value = []
        self.assertEqual(publicar_documento(db, sp, datos), "trasladado")
        sp.trasladar_pdf.assert_called_once()
        sp.subir.assert_not_called()
        sp.carpeta_hija.assert_any_call("procesadas", "2026")
        self.assertEqual(sp.carpeta_proveedor.call_args.args[0], sp.carpeta_hija.return_value)
        sp.estado_de_item.return_value = PROCESADAS
        self.assertEqual(publicar_documento(db, sp, replace(datos, estado=REVISION)), "existente")
        sp.trasladar_pdf.assert_called_once()
        sp.estado_de_item.return_value = None
        with self.assertRaisesRegex(ValueError, "fuera de las carpetas"):
            publicar_documento(db, sp, datos)
        sp.subir.assert_not_called()

    def test_origenes_no_identificados_solo_indicios_de_proveedor(self):
        with TemporaryDirectory() as carpeta:
            salida = Path(carpeta)
            archivo = salida / "06. Pendientes de identificar" / "doc.pdf"
            archivo.parent.mkdir()
            archivo.write_bytes(b"PDF de prueba")
            fila = dict(clasificacion="pendiente", tipo_documento="desconocido", estado="Pendiente",
                        sha256=sha256(archivo), ruta_destino=str(archivo.relative_to(salida)),
                        observacion_visual="tipo_documento: factura | destinatario_nif: B15794092")
            self.assertEqual(datos_publicables(fila, salida).estado, NO_IDENTIFICADAS)
            self.assertIsNone(datos_publicables(dict(fila, observacion_visual="tipo_documento: factura"), salida))
            self.assertIsNone(datos_publicables(dict(fila, emisor_nif="B15794092"), salida))
