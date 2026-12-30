"""Servidor local de revisión documental del piloto.

Solo escucha en el puerto publicado por Docker en 127.0.0.1. Lee la última
ronda de PostgreSQL, permite modificar un campo y regenera HTML/Excel/CSV.
No exige autenticación ni permisos de usuario; solo protege el formulario
local con un token automático. Graph solo se usa en la sincronización en lote,
en segundo plano; nunca para guardar una corrección. No usa OpenAI.
"""

from . import traza
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import RLock, Thread
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, unquote, quote
import html
import hashlib
import json
import os
import re
import secrets

from .almacenamiento import preparar_cache
from .configuracion import CARPETAS
from .exportar_csv import escribir_csv, escribir_csv_materiales
from .exportar_excel import exportar_excel
from .informes import generar_informe_html, enlace_pdf_informe
from .revisiones import preparar_revisiones, cargar_ronda, aplicar_revisiones, registrar_cambios, huellas_pendientes_sync
from .historial import preparar_historial, importar_ultima_ronda, listar_ejecuciones, RegistroEjecucion
from .historial_informe import generar_historial

SALIDA = Path("/salida")
PUERTO = 8765
HOST = f"127.0.0.1:{PUERTO}"
# Ambas direcciones son locales. No se admiten nombres de red ni de terceros.
HOSTS_LOCALES = frozenset({HOST, f"localhost:{PUERTO}"})
TOKEN = secrets.token_urlsafe(32)
# Dos modificaciones no deben regenerar simultáneamente los mismos archivos.
BLOQUEO_EDICION = RLock()
# El trabajador y las peticiones HTTP tienen conexiones PostgreSQL separadas.
# Solo el trabajador posee el bloqueo del repositorio durante operaciones Graph.
SYNC_EN_CURSO = False
SYNC_POSEE_REPOSITORIO = False
SYNC_ERROR = ""
SYNC_GENERACION = 0
SYNC_REPETIR = False
SYNC_ULTIMO_INFORME = {"pendientes": 0, "resultado": {}}



def proxy_autorizado(headers):
    """El modo web solo acepta peticiones autenticadas desde la API B2B."""
    if os.getenv("BU_AGENT_WEB_MODE", "").lower() != "true":
        return True
    secreto = os.getenv("JWT_SECRET", "")
    if not secreto or secreto == "desarrollo_local_cambiar":
        return False
    esperado = hashlib.sha256(("bu-agente-facturas-v1:" + secreto).encode()).hexdigest()
    recibido = headers.get("X-BU-Agent-Token", "")
    return isinstance(recibido, str) and secrets.compare_digest(recibido, esperado)


def host_local_valido(host):
    """Solo acepta las dos direcciones del editor publicado en el Mac."""
    return isinstance(host, str) and host.lower() in HOSTS_LOCALES


def origen_local_valido(host, origen):
    """Safari puede omitir el origen o enviarlo como null en formularios.

    No hay autorización por usuario. El token automático sigue impidiendo
    que una página externa pueda generar cambios en el editor local.
    """
    if not host_local_valido(host):
        return False
    return origen in (None, "", "null") or (isinstance(origen, str)
        and origen.lower() in {f"http://{nombre}" for nombre in HOSTS_LOCALES})


def h(valor):
    """Escapa valores de terceros tanto en atributos como en contenido HTML."""
    return html.escape(str(valor if valor is not None else ""), quote=True)


def regenerar(db, salida, actualizar_datos=True):
    """Actualiza las exportaciones usando la última ronda y la auditoría."""
    salida.mkdir(parents=True, exist_ok=True)
    originales, resumen = cargar_ronda(db)
    filas = aplicar_revisiones(db, originales)
    # Las modificaciones humanas alimentan el perfil sin descargar el PDF.
    from .memoria_proveedores import preparar_memoria, aprender_ronda
    preparar_memoria(db)
    if actualizar_datos:
        aprender_ronda(db, filas)
    from .procedencia import documentos_unicos
    from .informes import estado_visible
    unicos = [f for f in documentos_unicos(filas) if f.get("estado") != "Duplicado contenido"]
    resumen["estados_informe"] = dict(Counter(estado_visible(f)[0] for f in unicos))
    resumen["clasificaciones_unicas"] = dict(Counter(f["clasificacion"] for f in unicos))
    resumen["estados"] = dict(Counter(f.get("estado") for f in filas))
    resumen["estados_detalle"] = dict(Counter(f.get("estado_detalle") or "No aplica" for f in filas))
    resumen["lineas_por_revisar"] = sum(int(f.get("lineas_por_revisar") or 0) for f in filas)
    if sincronizacion_habilitada() or resumen.get("sincronizacion_sharepoint"):
        pendientes = huellas_pendientes_sync(db, originales, resumen)
        resumen["cambios_sharepoint_pendientes"] = len(pendientes)
        resumen["huellas_sharepoint_pendientes"] = sorted(pendientes)
    escribir_csv(salida / "registro_documentos.csv", filas)
    escribir_csv_materiales(salida, filas)
    exportar_excel(salida, filas)
    generar_informe_html(salida, filas, resumen)
    if actualizar_datos and os.getenv("BU_BUZON"):
        from app.importar_documentos_ia import importar
        importar(salida / "registro_documentos.csv", os.environ["BU_BUZON"], salida / "detalle_materiales.csv")
    (salida / "consumo_api.json").write_text(json.dumps(resumen, indent=2, ensure_ascii=False), encoding="utf-8")
    with BLOQUEO_EDICION:
        SYNC_ULTIMO_INFORME.update(pendientes=resumen.get("cambios_sharepoint_pendientes", 0),
                                   resultado=resumen.get("sincronizacion_sharepoint") or {})
    return resumen


def sincronizacion_habilitada():
    return os.getenv("BU_BUZON") == "consolidado" and os.getenv("SHAREPOINT_PUBLICAR", "").lower() == "true"


@traza.registrar
def sincronizar_editor(db, salida, huellas=None):
    """Registra el intento y actualiza inventario sin volver a analizar."""
    from .sincronizacion_sharepoint import sincronizar, conectar_sync
    from .tiempos import fecha_proceso
    preparar_historial(db)
    if huellas is None:
        originales, meta = cargar_ronda(db)
        if not huellas_pendientes_sync(db, originales, meta):
            return {"coincide": True, "procesados": 0}
        huellas = "cambios"
    registro = RegistroEjecucion(db, "Sincronización de cambios")
    registro.etapa("Sincronización de carpetas")
    try:
        resultado = sincronizar(db, conectar_sync(), salida, registro, solo_huellas=huellas)
        registro.cerrar("Completado" if resultado["coincide"] else "Con incidencias")
        return resultado
    except Exception as error:
        traza.error(error)
        # La edición ya está guardada. No se oculta el fallo ni se pierde
        # el último inventario; el botón permite reintentar.
        db.rollback()
        originales, resumen = cargar_ronda(db)
        previo = dict(resumen.get("sincronizacion_sharepoint") or {})
        previo.update(coincide=False, errores=1,
                      detalles=["La sincronización no terminó: " + type(error).__name__])
        previo["ultimo_intento"] = fecha_proceso()[0]
        resumen["sincronizacion_sharepoint"] = previo
        from .revisiones import guardar_ronda
        guardar_ronda(db, originales, resumen)
        registro.cerrar("Error", type(error).__name__)
        return previo


def estado_sync_editor():
    """Consulta barata: no toca Graph ni reconstruye el informe."""
    with BLOQUEO_EDICION:
        resultado = SYNC_ULTIMO_INFORME["resultado"]
        pendientes = SYNC_ULTIMO_INFORME["pendientes"]
        return {"ok": True, "en_curso": SYNC_EN_CURSO, "generacion": SYNC_GENERACION,
                "pendientes": pendientes, "coincide": bool(resultado.get("coincide")) and not pendientes,
                "fecha": resultado.get("fecha") or "", "errores": resultado.get("errores", 0),
                "error": SYNC_ERROR}


def trabajador_sincronizacion():
    """Una conciliación física por lote, fuera del hilo de la petición HTTP.

    Mientras posee el bloqueo exclusivo del repositorio se permite que el
    editor del mismo proceso escriba nuevas revisiones (otra conexión). No
    se permite otro proceso de publicación. La escritura de revisiones no
    toca la ronda automática; la marca confirmada evita perder esos cambios.
    """
    global SYNC_EN_CURSO, SYNC_POSEE_REPOSITORIO, SYNC_ERROR, SYNC_GENERACION, SYNC_REPETIR
    from .sincronizacion_sharepoint import bloqueo_repositorio
    db = contexto = None
    tomado = False
    try:
        db = preparar_cache(SALIDA / "estado_documentos.sqlite3")
        with BLOQUEO_EDICION:
            contexto = bloqueo_repositorio(db)
            contexto.__enter__()
            tomado = True
            SYNC_POSEE_REPOSITORIO = True
            preparar_revisiones(db)
        resultado = sincronizar_editor(db, SALIDA)
        with BLOQUEO_EDICION:
            regenerar(db, SALIDA)
            if not resultado.get("coincide"):
                SYNC_ERROR = "La conciliación terminó con diferencias. Consulta el historial y reintenta."
    except Exception as error:
        traza.error(error)
        print(f"Error en sincronización de fondo: {type(error).__name__}", flush=True)
        with BLOQUEO_EDICION:
            SYNC_ERROR = ("No se pudo completar la sincronización. "
                          "Las revisiones guardadas siguen pendientes; vuelve a intentarlo.")
    finally:
        with BLOQUEO_EDICION:
            try:
                if tomado:
                    contexto.__exit__(None, None, None)
            finally:
                try:
                    if db is not None:
                        db.close()
                finally:
                    SYNC_POSEE_REPOSITORIO = False
                    SYNC_EN_CURSO = False
                    SYNC_GENERACION += 1
                    if SYNC_REPETIR:
                        SYNC_REPETIR = False
                        solicitar_sincronizacion()


def solicitar_sincronizacion():
    """Evita trabajos duplicados. Devuelve inmediatamente aunque Graph sea lento."""
    global SYNC_EN_CURSO, SYNC_ERROR, SYNC_REPETIR
    with BLOQUEO_EDICION:
        if SYNC_EN_CURSO:
            SYNC_REPETIR = True
            return False
        SYNC_EN_CURSO = True
        SYNC_ERROR = ""
        try:
            Thread(target=trabajador_sincronizacion, name="bu-sync-sharepoint", daemon=True).start()
        except BaseException:
            SYNC_EN_CURSO = False
            raise
        return True


VERSION = secrets.token_hex(8)


def actualizar_tras_proceso():
    """Solo el lanzador local señala el cierre. La web sigue sirviendo el informe anterior."""
    import time
    from .sincronizacion_sharepoint import bloqueo_repositorio
    global VERSION
    aviso = Path("/tmp/bu-actualizar")
    while True:
        time.sleep(2)
        if not aviso.exists():
            continue
        try:
            with BLOQUEO_EDICION:
                if SYNC_EN_CURSO:
                    continue
                db = preparar_cache(SALIDA / "estado_documentos.sqlite3")
                try:
                    with bloqueo_repositorio(db):
                        aviso.unlink(missing_ok=True)
                        if db.execute("SELECT repositorio FROM ultima_ronda WHERE repositorio=?", (db.repositorio,)).fetchone():
                            regenerar(db, SALIDA)
                        VERSION = secrets.token_hex(8)
                finally:
                    db.close()
        except Exception as exc:
            print("Actualización del dashboard:", type(exc).__name__, flush=True)
            time.sleep(8)


class RevisionHTTP(BaseHTTPRequestHandler):
    """Sirve informes y formularios autorizados; no lista directorios."""

    def responder(self, estado, contenido, tipo="text/html; charset=utf-8"):
        """Envía una respuesta privada, sin caché del navegador."""
        self.send_response(estado)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(contenido)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(contenido)

    def solicita_json(self):
        """Reconoce el formulario modal sin cambiar los accesos HTTP antiguos."""
        return self.command == "POST" and "application/json" in self.headers.get("Accept", "")

    def responder_json(self, codigo, datos):
        """Devuelve el resultado del guardado y su mensaje sin redireccionar."""
        self.responder(codigo, json.dumps(datos, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

    def error(self, mensaje, codigo=400, guardado=False):
        if self.solicita_json():
            self.responder_json(codigo, {"ok": False, "mensaje": mensaje, "guardado": guardado})
        else:
            self.responder(codigo, f'<meta charset="utf-8"><h2>{h(mensaje)}</h2><p><a href="/">Volver al informe</a></p>'.encode())

    def do_GET(self):
        if not proxy_autorizado(self.headers):
            self.error("Acceso no autorizado.", 403)
            return
        if not host_local_valido(self.headers.get("Host")):
            self.error("Usa la dirección local indicada.", 403)
            return
        ruta = urlsplit(self.path)
        if ruta.path == "/salud":
            self.responder_json(200, {"ok": True})
            return
        if ruta.path == "/registro-agente":
            archivo = SALIDA / "ejecucion-agente.log"
            if not archivo.is_file():
                self.responder(200, "Todavía no hay registros de ejecución.".encode("utf-8"), "text/plain; charset=utf-8")
                return
            try:
                with archivo.open("rb") as registro:
                    registro.seek(0, 2)
                    registro.seek(max(0, registro.tell() - 100000))
                    contenido = registro.read().decode("utf-8", errors="replace").encode("utf-8")
            except FileNotFoundError:
                contenido = "Iniciando una nueva ejecución…".encode("utf-8")
            self.responder(200, contenido, "text/plain; charset=utf-8")
            return
        if ruta.path == "/control-agente":
            try:
                from .control_b2b import estado
                self.responder_json(200, {"ok": True, **estado(), "token": TOKEN})
            except Exception:
                self.responder_json(503, {"ok": False, "mensaje": "No se pudo consultar la configuración."})
            return
        if ruta.path == "/version-informe":
            self.responder_json(200, {"version": VERSION})
            return
        if ruta.path == "/estado-sincronizacion":
            self.responder_json(200, estado_sync_editor())
            return
        if ruta.path == "/exclusiones":
            from .reglas_correo import pagina
            try:
                db=preparar_cache(SALIDA / "estado_documentos.sqlite3")
                try: contenido=pagina(db,TOKEN)
                finally: db.close()
                self.responder(200,contenido)
            except Exception:
                self.error("Revisa la instalación de la tabla de exclusiones.",503)
            return
        if ruta.path == "/memoria":
            from .memoria_informe import generar_memoria
            try:
                db = preparar_cache(SALIDA / "estado_documentos.sqlite3")
                try:
                    contenido = generar_memoria(db)
                finally:
                    db.close()
                self.responder(200, contenido.encode("utf-8"))
            except Exception as error:
                traza.error(error)
                print(f"Error al consultar memoria: {type(error).__name__}", flush=True)
                self.error("No se pudo consultar la memoria de proveedores.", 500)
            return
        if ruta.path == "/historial":
            try:
                pagina = int(parse_qs(ruta.query).get("pagina", ["1"])[0])
                if not 1 <= pagina <= 100000:
                    raise ValueError
            except ValueError:
                self.error("Página inválida.")
                return
            try:
                db = preparar_cache(SALIDA / "estado_documentos.sqlite3")
                try:
                    filas, total = listar_ejecuciones(db, pagina)
                finally:
                    db.close()
                self.responder(200, generar_historial(filas, total, pagina).encode("utf-8"))
            except Exception as error:
                traza.error(error)
                print(f"Error al consultar historial: {type(error).__name__}", flush=True)
                self.error("No se pudo consultar el historial. Comprueba PostgreSQL.", 500)
            return
        if ruta.path == "/revisar":
            # Compatibilidad con enlaces de informes de versiones anteriores.
            consulta = parse_qs(ruta.query)
            huella = consulta.get("sha", [""])[0]
            if not re.fullmatch(r"[a-fA-F0-9]{64}", huella):
                self.error("Documento no disponible", 404)
                return
            prefijo = "detalle" if "linea" in consulta else "documento"
            self.send_response(303)
            self.send_header("Location", f"/#{prefijo}-{quote(huella)}")
            self.end_headers()
            return
        relativo = unquote(ruta.path.lstrip("/")) or "informe_procesamiento.html"
        archivo = (SALIDA / relativo).resolve()
        tipos = {"informe_procesamiento.html": "text/html; charset=utf-8",
                 "registro_documentos.xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                 "registro_documentos.csv": "text/csv; charset=utf-8",
                 "detalle_materiales.csv": "text/csv; charset=utf-8"}
        tipo = tipos.get(relativo)
        if not tipo and archivo.suffix.lower() == ".pdf" and enlace_pdf_informe(SALIDA, relativo):
            tipo = "application/pdf"
        if not tipo or not archivo.is_relative_to(SALIDA.resolve()) or not archivo.is_file():
            self.error("Archivo no disponible", 404)
            return
        version = VERSION
        contenido = archivo.read_bytes()  # El HTML se publica de forma atómica.
        if relativo == "informe_procesamiento.html":
            if b"<!--estado-ejecuciones-->" in contenido:
                from .historial_informe import panel_ejecuciones
                try:
                    db = preparar_cache(SALIDA / "estado_documentos.sqlite3")
                    try:
                        panel = panel_ejecuciones(db)
                    finally:
                        db.close()
                except Exception:
                    panel = '<p role="alert">No se pudo verificar la última ejecución. Consulta el historial.</p>'
                contenido = contenido.replace(b"<!--estado-ejecuciones-->", panel.encode(), 1)
            # Los formularios no tienen credenciales de usuario, y el token
            # técnico se carga con cada página para evitar sesiones antiguas.
            contenido = contenido.replace(b'name="token" value="__BU_TOKEN_REVISION__"',
                                          f'name="token" value="{TOKEN}"'.encode())
            contenido = contenido.replace(f"http://{HOST}/revisar?".encode(), b"/revisar?")
            auto = b"""<script>
(() => {
  const version = "VERSION_BU";
  setInterval(async () => {
    try {
      const r = await fetch('/version-informe',{cache:'no-store'});
      if (!r.ok) return;
      const nueva = (await r.json()).version;
      if (nueva && nueva !== version && !document.querySelector('dialog[open]')) location.reload();
    } catch {}
  },5000);
})();
</script>""".replace(b"VERSION_BU", version.encode())
            js=Path(__file__).with_name("correo_bu.js").read_bytes().replace(b"TOKEN_CORREO_BU",TOKEN.encode())
            contenido = contenido.replace(b"</body>", auto+b"<script>"+js+b"</script></body>",1)
        self.responder(200, contenido, tipo)

    def do_POST(self):
        if not proxy_autorizado(self.headers):
            self.error("Acceso no autorizado.", 403)
            return
        if self.path not in ("/exclusiones", "/guardar", "/sincronizar", "/correo-bu", "/programacion-agente", "/ejecutar-agente"):
            self.error("Ruta no disponible.", 404)
            return
        if not origen_local_valido(self.headers.get("Host"), self.headers.get("Origin")):
            self.error("Abre el informe directamente en localhost:8765.", 400)
            return
        guardado = False
        try:
            longitud = int(self.headers.get("Content-Length", "0"))
            if not 0 < longitud <= 65536:
                raise ValueError("Solicitud demasiado grande.")
            datos = parse_qs(self.rfile.read(longitud).decode(), keep_blank_values=True, max_num_fields=100)
            if not secrets.compare_digest(datos.get("token", [""])[0], TOKEN):
                self.error("El informe quedó desactualizado. Recarga localhost:8765 e inténtalo otra vez.", 400)
                return
            if self.path in ("/programacion-agente", "/ejecutar-agente"):
                from .control_b2b import ejecutar, programar
                try:
                    if self.path == "/programacion-agente":
                        activa = datos.get("activa", [""])[0]
                        if activa not in ("true", "false"):
                            raise ValueError("La programación indicada no es válida.")
                        unidad = datos.get("unidad", ["minutos"])[0]
                        cantidad = int(datos.get("intervalo", ["0"])[0])
                        factores = {"horas": 60, "dias": 1440, "minutos": 1}
                        if unidad not in factores or cantidad < 1:
                            raise ValueError("Selecciona una frecuencia válida.")
                        desde = datos.get("desde", [""])[0] or None
                        hasta = datos.get("hasta", [""])[0] or None
                        resultado = programar(activa == "true", cantidad * factores[unidad], desde, hasta)
                        self.responder_json(200, {"ok": True, **resultado})
                    else:
                        desde = datos.get("desde", datos.get("fecha", [""]))[0] or None
                        hasta = datos.get("hasta", [""])[0] or None
                        if "desde" not in datos and desde and not hasta:
                            hasta = desde  # Compatibilidad con la pantalla anterior.
                        ejecutar(desde, hasta)
                        self.responder_json(200, {"ok": True, "mensaje": "Procesamiento iniciado."})
                except ValueError as error:
                    self.responder_json(400, {"ok": False, "mensaje": str(error)})
                return
            if self.path == "/exclusiones":
                from .reglas_correo import atender
                with BLOQUEO_EDICION:
                    db=preparar_cache(SALIDA / "estado_documentos.sqlite3")
                    try: salida_reglas=atender(db,datos)
                    finally: db.close()
                self.responder_json(200,salida_reglas)
                return
            from .sincronizacion_sharepoint import bloqueo_repositorio
            if self.path == "/correo-bu":
                from .correo_bu import consultar
                try:
                    db=preparar_cache(SALIDA / "estado_documentos.sqlite3")
                    try:
                        correos=consultar(db,datos.get("ids",[""])[0].split())
                    finally:
                        db.close()
                except Exception as exc:
                    print("Error de consulta de correo",type(exc).__name__,flush=True)
                    self.responder_json(503,{"ok":False})
                    return
                self.responder_json(200,correos)
                return
            if self.path == "/sincronizar":
                if not sincronizacion_habilitada():
                    raise ValueError("SharePoint no está habilitado en el editor consolidado.")
                iniciada = solicitar_sincronizacion()
                if self.solicita_json():
                    self.responder_json(202, {"ok": True, "iniciada": iniciada, "en_curso": True})
                else:
                    self.send_response(303)
                    self.send_header("Location", "/?sync=1")
                    self.end_headers()
                return
            huella = datos.get("sha", [""])[0]
            linea = datos.get("linea", [""])[0]
            campo = datos.get("campo", [""])[0]
            if not campo:
                raise ValueError("Selecciona el dato que vas a modificar.")
            cambios = {campo: datos.get("valor", [""])[0]}
            with BLOQUEO_EDICION:
                db = preparar_cache(SALIDA / "estado_documentos.sqlite3")
                try:
                    # Si el trabajador de este editor posee el bloqueo, puede
                    # guardar otra revisión sin competir por los movimientos.
                    # Si es un proceso CLI externo, se mantiene la exclusión.
                    from contextlib import nullcontext
                    with (bloqueo_repositorio(db) if sincronizacion_habilitada() and not SYNC_POSEE_REPOSITORIO else nullcontext()):
                        preparar_revisiones(db)
                        originales, _ = cargar_ronda(db)
                        fila = next((f for f in originales if f.get("sha256") == huella and f.get("estado") != "Duplicado contenido"), None)
                        if fila is None:
                            raise ValueError("Documento no disponible.")
                        if campo == "corroborar_bu":
                            from .corroborar_bu import guardar
                            guardar(db,originales,fila,datos)
                        elif campo == "elegir_pdf":
                            from .versiones_documento import elegir_version
                            elegir_version(db,originales,huella,datos.get("version",[""])[0])
                        elif campo in ("alta","eliminar","restaurar"):
                            from .lineas_manuales import registrar
                            registrar(db,fila,campo,linea,{k:v[0] for k,v in datos.items()})
                        else:
                            registrar_cambios(db, fila, linea, cambios)
                        guardado = True
                        regenerar(db, SALIDA)
                finally:
                    db.close()
        except (ValueError, KeyError) as error:
            traza.error(error)
            if guardado:
                self.error("La modificación se guardó, pero no se completó la exportación: "
                           + str(error) + ". Reinicia revisar_facturas.sh para sincronizar los datos.",
                           500, guardado=True)
            else:
                self.error(str(error))
            return
        except Exception as error:
            traza.error(error)
            # No se muestra una cadena de conexión ni un mensaje interno de
            # PostgreSQL en el navegador; se registra solo el tipo de error.
            print(f"Error al modificar: {type(error).__name__}", flush=True)
            mensaje = ("La modificación se guardó, pero no se completó la actualización. "
                       "Reinicia revisar_facturas.sh." if guardado else
                       "No se pudo completar la modificación. Comprueba PostgreSQL y recarga el informe.")
            self.error(mensaje, 500, guardado=guardado)
            return
        if sincronizacion_habilitada():
            try:
                solicitar_sincronizacion()
            except Exception as error:
                traza.error(error)
                print("No se pudo iniciar la sincronización automática; el cambio sigue guardado.", flush=True)
        destino = "/?guardado=1#" + ("detalle-" if linea else "documento-") + quote(huella)
        if self.solicita_json():
            self.responder_json(200, {"ok": True, "url": destino, "sincronizacion_pendiente": sincronizacion_habilitada()})
        else:
            self.send_response(303)
            self.send_header("Location", destino)
            self.end_headers()


def main():
    """Atiende conexiones simultáneas; serializa únicamente las modificaciones."""
    SALIDA.mkdir(parents=True, exist_ok=True)
    db = preparar_cache(SALIDA / "estado_documentos.sqlite3")
    try:
        preparar_revisiones(db)
        preparar_historial(db)
        importar_ultima_ronda(db)
        # Al arrancar, reaplica también las modificaciones ya guardadas antes
        # de un error de exportación. No relee PDF, correo ni llama a IA.
        if db.execute("SELECT repositorio FROM ultima_ronda WHERE repositorio=?", (db.repositorio,)).fetchone():
            regenerar(db, SALIDA)
        else:
            # La recepción sola también puede consultar el historial.
            generar_informe_html(SALIDA, [], {})
    finally:
        db.close()
    if os.getenv("BU_AGENT_WEB_MODE", "").lower() == "true":
        from .control_b2b import preparar, iniciar_programador
        preparar()
        iniciar_programador()
    if sincronizacion_habilitada() and SYNC_ULTIMO_INFORME["pendientes"]:
        solicitar_sincronizacion()
    print(f"Informe editable en http://{HOST} o http://localhost:{PUERTO}", flush=True)
    Thread(target=actualizar_tras_proceso,daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PUERTO), RevisionHTTP).serve_forever()


if __name__ == "__main__":
    main()

# Correo BU 1

# BU corroborar 1

# BU reglas SQL 1
