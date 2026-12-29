"""Prueba procedencia, cola y resolución sin acceder a buzones reales."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock
from app.documentos_ia.procedencia import BUZONES, MODO_CONSOLIDADO, asignar_procedencias, documentos_unicos, origen_archivo
from app.documentos_ia.cola_sharepoint import registrar_entrada, resolver_entrada
from app.documentos_ia.destinos_sharepoint import datos_publicables, PROCESADAS, REVISION, NO_IDENTIFICADAS
from app.documentos_ia.almacenamiento import sha256
from app.documentos_ia.sharepoint_graph import SharePoint


class TestColaConsolidada(TestCase):

    def test_fuentes_reales_y_vista_unica(self):
        filas = [dict(sha256="a"*64, archivo_original=f"{buzon}/correo/F.pdf",
                      estado="Clasificado" if i == 0 else "Duplicado contenido")
                 for i, buzon in enumerate(BUZONES)]
        asignar_procedencias(filas, MODO_CONSOLIDADO)
        self.assertEqual(filas[1]["buzon_origen"], BUZONES[1])
        self.assertEqual(filas[1]["archivo_origen_buzon"], "correo/F.pdf")
        self.assertEqual(set(filas[0]["buzones_documento"].split(" | ")), set(BUZONES))
        self.assertEqual(len(documentos_unicos(filas)), 1)
        self.assertEqual(len(filas), 2)
        with self.assertRaises(ValueError):
            origen_archivo("otro@example.com/F.pdf", MODO_CONSOLIDADO)

    def test_mismo_pdf_en_dos_buzones_solo_sube_una_vez(self):
        with TemporaryDirectory() as carpeta:
            pdf = Path(carpeta) / "Factura.pdf"
            pdf.write_bytes(b"contenido identico")
            db, sp = MagicMock(), MagicMock()
            sp.drive, sp.raiz = "drive", "root"
            sp.estados = {REVISION: "revision"}
            sp.hijos.return_value = []
            sp.carpeta_hija.return_value = "buzon"
            sp.subir.return_value = {"id": "temporal"}
            db.execute.return_value.fetchone.side_effect = [None, None, None, ("temporal", "pendiente")]
            self.assertEqual(registrar_entrada(db, sp, pdf, BUZONES[0], "1/F.pdf"), "subido")
            self.assertEqual(registrar_entrada(db, sp, pdf, BUZONES[1], "2/F.pdf"), "existente")
            self.assertEqual(sp.subir.call_count, 1)
            fuentes = [a.args[1] for a in db.execute.call_args_list if "INSERT INTO fuentes_cola_sharepoint" in a.args[0]]
            self.assertEqual({f[2] for f in fuentes}, set(BUZONES))

    def test_reutiliza_carpeta_existente_sin_crearla(self):
        sp = SharePoint.__new__(SharePoint)
        sp.hijos = MagicMock(return_value=[{"id": "emma", "name": BUZONES[0], "folder": {}}])
        sp.graph = MagicMock()
        self.assertEqual(sp.carpeta_hija("revision", BUZONES[0]), "emma")
        sp.graph.assert_not_called()

    def test_pendiente_permanece_y_procesado_se_mueve(self):
        with TemporaryDirectory() as carpeta:
            salida = Path(carpeta)
            pdf = salida / "01. Facturas proveedores" / "F.pdf"
            pdf.parent.mkdir()
            pdf.write_bytes(b"pdf valido")
            fila = dict(sha256=sha256(pdf), ruta_destino=str(pdf.relative_to(salida)),
                        clasificacion="factura_proveedor", estado="Clasificado",
                        emisor_nombre="Proveedor", emisor_nif="B12345678",
                        destinatario_nif="B15794092", destinatario_nombre="Bermúdez Ulloa", fecha_documento="2026-12-18",
                        numero_documento="F", estado_detalle="Detalle corroborado",
                        base_imponible="100", iva="21", importe_total="121", validacion_importes="Cuadra", tabla_completa_detalle=True,
                        lineas_materiales=[{"referencia_material":"R1", "cantidad":"1", "estado_linea":"Corroborada"}])
            db, sp = MagicMock(), MagicMock()
            sp.drive, sp.raiz = "drive", "root"
            sp.estados = {REVISION: "revision"}
            db.execute.return_value.fetchone.return_value = ("id", BUZONES[0], "pendiente")
            item = {"id": "id", "name": "temporal.pdf", "parentReference": {"id": "emma"}, "eTag": "v1", "file": {}}
            sp.obtener.return_value = item
            sp.estado_de_item.return_value = REVISION
            sp.huella_remota.return_value = fila["sha256"]
            sp.hijos.return_value = []
            destino = MagicMock(return_value="proveedor")
            incompleto = dict(fila, estado="Clasificado - revisar", importe_total="")
            self.assertEqual(resolver_entrada(db, sp, incompleto, datos_publicables(incompleto, salida),
                                              salida, destino), "pendiente")
            sp.obtener.assert_not_called()
            self.assertEqual(resolver_entrada(db, sp, fila, datos_publicables(fila, salida),
                                              salida, destino), "trasladado")
            sp.trasladar_pdf.assert_called_once_with(item, "proveedor", "F_2026-12-18.pdf")
            sp.subir.assert_not_called()
            sp.retirar_pdf.assert_not_called()
            propio = dict(fila, clasificacion="factura_propia", estado_detalle="Detalle no analizado")
            self.assertEqual(resolver_entrada(db, sp, propio, None, salida, destino), "pendiente")
            sp.retirar_pdf.assert_not_called()
            propio["estado_detalle"] = "Detalle corroborado"
            sp.carpeta_hija.return_value = "emma"
            self.assertEqual(resolver_entrada(db, sp, propio, None, salida, destino), "retirado")
            sp.retirar_pdf.assert_called_once_with(item)

    def test_retirada_condicionada_por_etag(self):
        sp = SharePoint.__new__(SharePoint)
        sp.base = "/drives/drive"
        sp.graph = MagicMock()
        sp.retirar_pdf({"id": "id", "file": {}, "eTag": "version-unica"})
        sp.graph.assert_called_once_with("/drives/drive/items/id", "DELETE", if_match="version-unica")
        with self.assertRaises(ValueError):
            sp.retirar_pdf({"id": "carpeta", "folder": {}, "eTag": "otra"})
