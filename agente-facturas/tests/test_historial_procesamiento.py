"""Prueba persistencia de rondas, métricas parciales y el visor concurrente."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from socket import create_connection
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch, MagicMock

from cache_pruebas import preparar_cache_pruebas
from app.documentos_ia import historial, historial_informe, servidor_revision as servidor
from app.documentos_ia.revisiones import preparar_revisiones, guardar_ronda
from app.documentos_ia.informes import generar_informe_html, enlace_sharepoint
from app.documentos_ia.flujo_sharepoint import actualizar_enlaces


class TestHistorial(TestCase):
    def test_historial_persistente_y_migracion_parcial(self):
        with TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "estado.sqlite3"
            db = preparar_cache_pruebas(ruta)
            preparar_revisiones(db)
            historial.preparar_historial(db)
            guardar_ronda(db, [], {"fecha_procesamiento": "2026-12-22T10:48:12+01:00", "pdf_revisados": 70,
                 "estados": {"Clasificado": 26, "Pendiente": 13, "Clasificado - revisar": 8, "Duplicado contenido": 23},
                 "llamadas_api_intentadas": 68, "coste_estimado_usd": "0.30961665"})
            historial.importar_ultima_ronda(db)
            historial.importar_ultima_ronda(db)
            ronda = historial.RegistroEjecucion(db, "Recepción y análisis", "2026-12-21")
            ronda.recepcion("emma", {"correos": 20, "subidos": 4, "asunto": "CONFIDENCIAL"}, True)
            ronda.recepcion("administracion", {"correos": 30, "subidos": 5}, True)
            ronda.etapa("Análisis")
            ronda.avance("analisis", {"pdf_revisados": 5, "llamadas_api_intentadas": 3,
                                     "estados": {"Duplicado contenido": 2}, "contenido": "NO GUARDAR"}, True)
            ronda.cerrar("Completado")
            segunda = historial.RegistroEjecucion(db, "Solo recepción")
            segunda.recepcion("emma", {"correos": 8, "correos_excluidos_asunto": 3})
            segunda.cerrar("Interrumpido")
            db.close()
            db = preparar_cache_pruebas(ruta)
            filas, total = historial.listar_ejecuciones(db)
            db.close()
            self.assertEqual(total, 3)
            anterior = next(f for f in filas if f["estado"] == "Histórico parcial")
            self.assertIsNone(anterior["inicio"])
            self.assertIsNone(anterior["segundos"])
            completa = next(f for f in filas if f["estado"] == "Completado")
            self.assertEqual(completa["metricas"]["recepcion"]["emma"]["subidos"], 4)
            self.assertEqual(completa["metricas"]["analisis"]["llamadas_api_intentadas"], 3)
            interrumpida = next(f for f in filas if f["estado"] == "Interrumpido")
            self.assertEqual(interrumpida["metricas"]["recepcion"]["emma"]["correos_excluidos_asunto"], 3)
            html = historial_informe.generar_historial(filas, total, 1)
            self.assertIn("0,3096 USD", html)
            self.assertIn("47", html)
            self.assertNotIn("CONFIDENCIAL", html)
            self.assertNotIn("NO GUARDAR", html)
            self.assertIn("Histórico parcial", html)

    def test_conexion_ociosa_no_bloquea_historial(self):
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            ruta = raiz / "estado.sqlite3"
            db = preparar_cache_pruebas(ruta)
            preparar_revisiones(db)
            historial.preparar_historial(db)
            historial.RegistroEjecucion(db, "Solo recepción").cerrar("Completado")
            db.close()
            (raiz / "informe_procesamiento.html").write_text("<html>Documentos</html>")
            with patch.object(servidor, "SALIDA", raiz), \
                 patch.object(servidor, "preparar_cache", side_effect=lambda _: preparar_cache_pruebas(ruta)), \
                 patch.object(servidor, "regenerar") as regenerar, \
                 ThreadingHTTPServer(("127.0.0.1", 0), servidor.RevisionHTTP) as http:
                t = Thread(target=http.serve_forever, daemon=True)
                t.start()
                try:
                    # El navegador puede abrir un socket sin enviar todavía GET.
                    with create_connection(http.server_address, timeout=2):
                        conexion = HTTPConnection("127.0.0.1", http.server_port, timeout=2)
                        conexion.request("GET", "/historial", headers={"Host": "localhost:8765"})
                        respuesta = conexion.getresponse()
                        cuerpo = respuesta.read().decode()
                        conexion.close()
                        self.assertEqual(respuesta.status, 200)
                        self.assertIn("Historial de procesamiento", cuerpo)
                        self.assertIn("Completado", cuerpo)
                        regenerar.assert_not_called()
                finally:
                    http.shutdown()
                    t.join(timeout=3)

    def test_pdf_visible_en_primera_columna_e_incidencias_plegadas(self):
        url = "https://bermudezulloa.sharepoint.com/sites/Administracion/Documentos%20compartidos/F.pdf"
        with TemporaryDirectory() as carpeta:
            fila = {"archivo_original": "F.pdf", "sha256": "a"*64, "numero_documento": "F-1",
                    "clasificacion": "factura_proveedor", "estado": "Clasificado - revisar",
                    "emisor_nif": "B12345678", "emisor_nombre": "", "observacion_visual": "emisor_nombre: Proveedor sugerido",
                    "sharepoint_url": url, "motivo": "Nombre del proveedor no corroborado"}
            html = generar_informe_html(Path(carpeta), [fila], {}).read_text()
            self.assertIn('<details class="panel-incidencias" id="panel-incidencias">', html)
            primera = html.split('<td class="numero-documento"', 1)[1].split('</td>', 1)[0]
            self.assertIn("Ver PDF", primera)
            self.assertIn(url, primera)
            self.assertIn("Proveedor sugerido", html)
            self.assertIn('<template id="plantilla-editar-cabecera-', html)
            self.assertIn('href="/historial"', html)
            self.assertEqual(enlace_sharepoint(url), url)
            self.assertEqual(enlace_sharepoint("https://externo.invalid/sites/Administracion/F.pdf"), "")

    def test_refrescar_enlaces_sin_descargar_o_mover(self):
        db, sp = MagicMock(), MagicMock()
        sp.obtener.return_value = {"id": "id-a", "file": {}, "webUrl":
           "https://bermudezulloa.sharepoint.com/sites/Administracion/F.pdf"}
        sp.estado_de_item.return_value = "01. Procesadas"
        with TemporaryDirectory() as carpeta, \
             patch("app.documentos_ia.flujo_sharepoint.cargar_ronda", return_value=([{"sha256": "a"}], {})), \
             patch("app.documentos_ia.flujo_sharepoint.objetos_registrados", return_value={"a": ("id-a", "emma")}), \
             patch("app.documentos_ia.flujo_sharepoint.guardar_ronda") as guardar, \
             patch("app.documentos_ia.flujo_sharepoint.regenerar"):
            errores = actualizar_enlaces(db, sp, Path(carpeta))
            self.assertEqual(errores, 0)
            self.assertEqual(guardar.call_args.args[1][0]["sharepoint_url"], sp.obtener.return_value["webUrl"])
        sp.descargar.assert_not_called()
        sp.trasladar_pdf.assert_not_called()

class RecuperacionGraph(TestCase):
    def test_lectura_y_escritura(self):
        from app.documentos_ia import sharepoint_graph as g
        url = "https://graph.microsoft.com/test"
        ok = MagicMock()
        ok.__enter__.return_value.read.return_value = b'{}'
        with patch.object(g, "sleep") as pausa, patch.object(g, "urlopen") as abrir:
            abrir.side_effect = [g.URLError("corte"), g.HTTPError(url,429,"",{"Retry-After":"9"},None),ok]
            self.assertEqual(g.solicitar(url), {})
            self.assertEqual([x.args[0] for x in pausa.call_args_list],[2,9])
            abrir.side_effect = g.HTTPError(url,403,"",{},None)
            with self.assertRaises(g.ErrorGraph):
                g.solicitar(url)
            abrir.side_effect = TimeoutError()
            with self.assertRaises(g.ConexionGraph):
                g.solicitar(url,"POST")
            self.assertEqual(abrir.call_count,5)

    def test_descarga_parcial(self):
        from app.documentos_ia import sharepoint_graph as g
        with TemporaryDirectory() as tmp, patch.object(g,"sleep"), patch.object(g,"build_opener") as op:
            archivo = Path(tmp)/"test.pdf"
            respuesta = op.return_value.open.return_value.__enter__.return_value
            respuesta.read.side_effect = [b"parcial",ConnectionResetError(),b"completo",b""]
            g.descargar_archivo("https://example.org/test",archivo)
            self.assertEqual(archivo.read_bytes(),b"completo")

    def test_aviso_anterior(self):
        with TemporaryDirectory() as tmp:
            db = preparar_cache_pruebas(Path(tmp)/"db")
            historial.preparar_historial(db)
            r = historial.RegistroEjecucion(db,"Recepción y análisis","2026-12-22")
            r.recepcion("emma",{"subidos":17},True)
            r.recepcion("administracion",{"subidos":18},True)
            r.etapa("Recuperación de PDF")
            r.cerrar("Error","RuntimeError")
            panel = historial_informe.panel_ejecuciones(db)
            for dato in ("35 adjuntos","22-12-2026","--sin-descarga",'role="alert"'):
                self.assertIn(dato,panel)
            db.close()
