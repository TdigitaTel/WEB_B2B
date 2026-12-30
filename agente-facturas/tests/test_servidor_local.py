"""Verifica que los dos hosts locales funcionen sin relajar la seguridad.

No utiliza documentos de la empresa ni se conecta a PostgreSQL u OpenAI.
La prueba HTTP se ejecuta en un puerto efímero de la máquina de pruebas.
"""
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from app.documentos_ia import servidor_revision as servidor


class TestServidorLocal(TestCase):
    def test_hosts_y_origenes(self):
        for host in ("127.0.0.1:8765", "localhost:8765"):
            self.assertTrue(servidor.host_local_valido(host))
            self.assertTrue(servidor.origen_local_valido(host, f"http://{host}"))
            self.assertFalse(servidor.origen_local_valido(host, "https://ejemplo.invalid"))
            self.assertTrue(servidor.origen_local_valido(host, None))
            self.assertTrue(servidor.origen_local_valido(host, "null"))
        self.assertFalse(servidor.host_local_valido("localhost.ejemplo.invalid:8765"))
        self.assertFalse(servidor.host_local_valido("192.168.1.1:8765"))
        self.assertTrue(servidor.origen_local_valido("localhost:8765", "http://127.0.0.1:8765"))

    def test_acceso_http_y_enlace_relativo(self):
        with TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            (raiz / "informe_procesamiento.html").write_text(
                '<a href="http://127.0.0.1:8765/revisar?sha=prueba">Revisar</a>')
            with patch.object(servidor, "SALIDA", raiz):
                with HTTPServer(("127.0.0.1", 0), servidor.RevisionHTTP) as http:
                    trabajador = Thread(target=http.serve_forever, daemon=True)
                    trabajador.start()
                    try:
                        for host in ("localhost:8765", "127.0.0.1:8765", "otra.red:8765"):
                            conexion = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                            conexion.request("GET", "/", headers={"Host": host})
                            respuesta = conexion.getresponse()
                            contenido = respuesta.read()
                            self.assertEqual(respuesta.status, 403 if host.startswith("otra") else 200)
                            if respuesta.status == 200:
                                self.assertIn(b'href="/revisar?sha=prueba"', contenido)
                            conexion.close()
                        conexion = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                        conexion.request("POST", "/guardar", body="token=incorrecto",
                                         headers={"Host": "localhost:8765", "Origin": "http://localhost:8765"})
                        respuesta = conexion.getresponse()
                        self.assertEqual(respuesta.status, 400)
                        self.assertIn("informe quedó desactualizado".encode(), respuesta.read())
                        conexion.close()
                    finally:
                        http.shutdown()
                        trabajador.join(timeout=3)

    def test_guardar_correccion_sin_origen_ni_usuario(self):
        """Un POST como el de Safari modifica un único campo y vuelve al detalle."""
        from unittest.mock import MagicMock
        from urllib.parse import urlencode

        huella = "a" * 64
        fila = {"sha256": huella, "estado": "Clasificado"}
        with TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            (raiz / "informe_procesamiento.html").write_text(
                '<input type="hidden" name="token" value="__BU_TOKEN_REVISION__">')
            with patch.object(servidor, "SALIDA", raiz), \
                    patch.object(servidor, "preparar_cache", return_value=MagicMock()), \
                    patch.object(servidor, "preparar_revisiones"), \
                    patch.object(servidor, "cargar_ronda", return_value=([fila], {})), \
                    patch.object(servidor, "registrar_cambios") as guardar, \
                    patch.object(servidor, "regenerar"):
                with HTTPServer(("127.0.0.1", 0), servidor.RevisionHTTP) as http:
                    trabajador = Thread(target=http.serve_forever, daemon=True)
                    trabajador.start()
                    try:
                        conexion = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                        conexion.request("GET", "/", headers={"Host": "localhost:8765"})
                        respuesta = conexion.getresponse()
                        contenido = respuesta.read()
                        self.assertIn(servidor.TOKEN.encode(), contenido)
                        self.assertNotIn(b"__BU_TOKEN_REVISION__", contenido)
                        conexion.close()
                        for origen in (None, "null"):
                            conexion = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                            datos = urlencode({"token": servidor.TOKEN, "sha": huella,
                                              "linea": "clave-material", "campo": "cantidad", "valor": "40"})
                            headers = {"Host": "localhost:8765", "Content-Type": "application/x-www-form-urlencoded"}
                            if origen is not None:
                                headers["Origin"] = origen
                            conexion.request("POST", "/guardar", body=datos, headers=headers)
                            respuesta = conexion.getresponse()
                            self.assertEqual(respuesta.status, 303)
                            self.assertEqual(respuesta.getheader("Location"), "/?guardado=1#detalle-" + huella)
                            respuesta.read()
                            conexion.close()
                        self.assertEqual(guardar.call_count, 2)
                        self.assertEqual(guardar.call_args.args[3], {"cantidad": "40"})
                    finally:
                        http.shutdown()
                        trabajador.join(timeout=3)

    def test_modal_json_valida_y_regenera_con_propuesta_invalida(self):
        """Un error mantiene el diálogo; un dato válido devuelve la URL del PDF."""
        import json
        from urllib.parse import urlencode
        from cache_pruebas import preparar_cache_pruebas
        from test_revision_manual import factura
        from app.documentos_ia import revisiones
        from app.documentos_ia.detalle_postgres import leer_lineas, COLUMNAS
        from decimal import Decimal

        raw = factura()
        raw["lineas_materiales"][0]["cantidad_propuesta"] = "40,00 unidades"
        clave = revisiones.clave_linea(raw["lineas_materiales"][0])
        with TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            def conectar(_):
                return preparar_cache_pruebas(raiz / "db")
            db = conectar(None)
            revisiones.preparar_revisiones(db)
            revisiones.guardar_ronda(db, [raw], {})
            db.close()
            # Igual que la importación real, valida el CSV después del guardado;
            # aquí no se requiere ningún servidor externo PostgreSQL.
            def importar_simulado(ruta, buzon, detalle):
                lineas = leer_lineas(detalle, {raw["sha256"]})
                self.assertEqual(dict(zip(COLUMNAS, lineas[raw["sha256"]][0]))["cantidad"], Decimal("40.00"))
            with patch.object(servidor, "SALIDA", raiz), \
                    patch.object(servidor, "preparar_cache", side_effect=conectar), \
                    patch.dict("os.environ", {"BU_BUZON": "prueba@example.invalid"}), \
                    patch("app.importar_documentos_ia.importar", side_effect=importar_simulado):
                with HTTPServer(("127.0.0.1", 0), servidor.RevisionHTTP) as http:
                    trabajador = Thread(target=http.serve_forever, daemon=True)
                    trabajador.start()
                    try:
                        for valor, esperado in (("cuarenta", 400), ("40,00", 200)):
                            conexion = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                            datos = urlencode({"token": servidor.TOKEN, "sha": raw["sha256"],
                                              "linea": clave, "campo": "cantidad", "valor": valor})
                            conexion.request("POST", "/guardar", body=datos,
                                headers={"Host": "localhost:8765", "Accept": "application/json",
                                         "Content-Type": "application/x-www-form-urlencoded"})
                            respuesta = conexion.getresponse()
                            resultado = json.loads(respuesta.read())
                            self.assertEqual(respuesta.status, esperado)
                            self.assertEqual(resultado["ok"], esperado == 200)
                            if esperado == 200:
                                self.assertEqual(resultado["url"], "/?guardado=1#detalle-" + raw["sha256"])
                            else:
                                self.assertFalse(resultado["guardado"])
                                self.assertIn("números", resultado["mensaje"])
                            conexion.close()
                    finally:
                        http.shutdown()
                        trabajador.join(timeout=3)
            db = conectar(None)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revisiones_manuales").fetchone()[0], 1)
            db.close()

    def test_guardar_no_usa_graph_y_boton_sync_en_segundo_plano(self):
        from unittest.mock import MagicMock
        from urllib.parse import urlencode
        from threading import Event
        from time import monotonic, sleep
        import json
        fila = {"sha256": "a"*64, "estado": "Clasificado"}
        db = MagicMock()
        db.es_postgres = False
        iniciado, terminar = Event(), Event()

        def simular_graph(*args):
            iniciado.set()
            if not terminar.wait(5):
                raise RuntimeError("Tiempo de prueba agotado")
            return {"coincide": True}

        with TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            with patch.object(servidor, "SALIDA", raiz), \
                    patch.object(servidor, "sincronizacion_habilitada", return_value=True), \
                    patch.object(servidor, "preparar_cache", return_value=db), \
                    patch.object(servidor, "preparar_revisiones"), \
                    patch.object(servidor, "cargar_ronda", return_value=([fila], {})), \
                    patch.object(servidor, "registrar_cambios") as guardar, \
                    patch.object(servidor, "sincronizar_editor", side_effect=simular_graph) as sincronizar, \
                    patch.object(servidor, "regenerar"):
                with HTTPServer(("127.0.0.1", 0), servidor.RevisionHTTP) as http:
                    trabajador = Thread(target=http.serve_forever, daemon=True)
                    trabajador.start()
                    try:
                        def enviar(ruta, datos=None):
                            conexion = HTTPConnection("127.0.0.1", http.server_port, timeout=2)
                            conexion.request("GET" if datos is None else "POST", ruta,
                                None if datos is None else urlencode(datos), headers={
                                "Host":"localhost:8765", "Accept":"application/json"})
                            respuesta = conexion.getresponse()
                            resultado = (respuesta.status, json.loads(respuesta.read()))
                            conexion.close()
                            return resultado
                        self.assertEqual(enviar("/sincronizar",{"token":"falso"})[0],400)
                        datos = {"token":servidor.TOKEN,"sha":fila["sha256"],
                                 "campo":"numero_documento","valor":"F21"}
                        self.assertEqual(enviar("/guardar",datos)[0],200)
                        guardar.assert_called_once()
                        sincronizar.assert_not_called()
                        self.assertEqual(enviar("/sincronizar",{"token":servidor.TOKEN})[0],202)
                        self.assertTrue(iniciado.wait(2))
                        self.assertTrue(enviar("/estado-sincronizacion")[1]["en_curso"])
                        self.assertFalse(terminar.is_set())
                        self.assertEqual(enviar("/guardar",dict(datos,valor="F22"))[0],200)
                        self.assertEqual(guardar.call_count,2)
                        self.assertEqual(enviar("/sincronizar",{"token":servidor.TOKEN})[1]["iniciada"],False)
                        sincronizar.assert_called_once_with(db,raiz)
                        terminar.set()
                        limite = monotonic()+3
                        while enviar("/estado-sincronizacion")[1]["en_curso"] and monotonic()<limite:
                            sleep(.02)
                        self.assertFalse(enviar("/estado-sincronizacion")[1]["en_curso"])
                    finally:
                        terminar.set()
                        limite = monotonic()+3
                        while servidor.SYNC_EN_CURSO and monotonic()<limite:
                            sleep(.02)
                        http.shutdown()
                        trabajador.join(timeout=3)
