"""Verifica los enlaces sin acceso a los documentos de la empresa."""
from unittest import TestCase
from unittest.mock import MagicMock
from app.documentos_ia.enlaces_sharepoint import ResolutorEnlaces, enlace_sharepoint


def sharepoint():
    sp = MagicMock()
    sp.url = ("https://bermudezulloa.sharepoint.com/sites/Administracion/"
              "Documentos%20compartidos/03.%20Facturas%20Proveedores")
    sp.carpeta = "03. Facturas Proveedores"
    sp.drive = "drive"
    sp.raiz = "raiz"
    sp.estados = {"02. Pendientes Revision": "revision"}
    sp.estado_de_item.return_value = "02. Pendientes Revision"
    return sp


class TestEnlacesSharePoint(TestCase):
    def test_ruta_graph_si_falta_weburl(self):
        sp = sharepoint()
        item = {"id": "item", "name": "Factura 20% #1.pdf", "file": {},
                "parentReference": {"driveId": "drive", "id": "emma",
                "path": "/drives/drive/root:/03.%20Facturas%20Proveedores/02.%20Pendientes%20Revision/emma%40bermudezulloa.es"},
                "@microsoft.graph.downloadUrl": "https://descarga.example/temporal?token=secreto"}
        enlace, origen = ResolutorEnlaces(sp).resolver(item)
        self.assertEqual(origen, "ruta_graph")
        self.assertEqual(enlace, sp.url + "/02.%20Pendientes%20Revision/emma%40bermudezulloa.es/Factura%2020%25%20%231.pdf")
        sp.obtener.assert_not_called()
        sp.descargar.assert_not_called()

    def test_padres_reales_si_faltan_weburl_y_path(self):
        sp = sharepoint()
        carpetas = {
            "emma": {"id": "emma", "name": "emma@bermudezulloa.es", "folder": {},
                     "parentReference": {"id": "revision", "driveId": "drive"}},
            "revision": {"id": "revision", "name": "02. Pendientes Revision", "folder": {},
                         "parentReference": {"id": "raiz", "driveId": "drive"}},
        }
        sp.obtener.side_effect = lambda id: carpetas[id]
        resolver = ResolutorEnlaces(sp)
        item = {"id": "a", "file": {}, "name": "F.pdf", "parentReference": {"id": "emma"}}
        enlace, origen = resolver.resolver(item)
        self.assertEqual(origen, "padres_graph")
        self.assertEqual(enlace, sp.url + "/02.%20Pendientes%20Revision/emma%40bermudezulloa.es/F.pdf")
        item["name"] = "F2.pdf"
        resolver.resolver(item)
        self.assertEqual(sp.obtener.call_count, 2)
        sp.descargar.assert_not_called()

    def test_no_construye_enlaces_fuera_de_la_carpeta(self):
        sp = sharepoint()
        sp.estado_de_item.return_value = None
        item = {"id": "a", "file": {}, "name": "F.pdf", "parentReference": {
            "driveId": "drive", "id": "otra", "path": "/drives/drive/root:/Carpeta%20externa"},
            "webUrl": "https://bermudezulloa.sharepoint.com/sites/Administracion/otra/F.pdf"}
        self.assertEqual(ResolutorEnlaces(sp).resolver(item), ("", "fuera_de_carpeta"))

    def test_rechaza_url_ajena_o_con_token(self):
        self.assertEqual(enlace_sharepoint("https://externo.invalid/sites/Administracion/F.pdf"), "")
        self.assertEqual(enlace_sharepoint("https://bermudezulloa.sharepoint.com/sites/Administracion/F.pdf?tempauth=secreto"), "")
        self.assertEqual(enlace_sharepoint("https://bermudezulloa.sharepoint.com/sites/Administracion/%2E%2E/F.pdf"), "")
