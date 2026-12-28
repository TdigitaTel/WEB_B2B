"""Recibe adjuntos de Outlook y los guarda inmediatamente en SharePoint.

Cada fichero no inline se lee desde Graph, se transporta por un archivo
temporal del contenedor y se deposita en la carpeta de su buzón. PostgreSQL
conserva los IDs de mensaje y adjunto para auditoría y futuras operaciones;
no se marca ningún mensaje como leído. Este módulo no usa OpenAI.
"""
from . import traza
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlencode
from itertools import islice
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from time import monotonic
import hashlib
import os

from .sharepoint_graph import GRAPH, solicitar, descargar_archivo, ErrorGraph
from .almacenamiento import nombre_adjunto_original, sha256
from .cola_sharepoint import clave_destino, registrar_entrada
from .destinos_sharepoint import REVISION
from .procedencia import BUZONES, leer_buzones
from .filtro_asuntos import asunto_permitido


def preparar_recepcion(db):
    """Guarda la recepción por los identificadores reales de Microsoft Graph."""
    db.execute("""CREATE TABLE IF NOT EXISTS recepcion_outlook (
        destino TEXT NOT NULL, buzon TEXT NOT NULL, mensaje_id TEXT NOT NULL,
        adjunto_id TEXT NOT NULL, nombre TEXT NOT NULL, recibido TEXT,
        sha256 TEXT, estado TEXT NOT NULL, motivo TEXT,
        actualizado_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY(destino,buzon,mensaje_id,adjunto_id))""")
    db.execute("ALTER TABLE recepcion_outlook ADD COLUMN IF NOT EXISTS resumen_bu TEXT")
    # Migración compatible con recepciones anteriores: asunto aún desconocido.
    db.execute("ALTER TABLE recepcion_outlook ADD COLUMN IF NOT EXISTS asunto TEXT")
    db.commit()


def paginas_correo(sp, ruta):
    """Recorre páginas con IDs inmutables y restringe las URL a Microsoft Graph."""
    comprobar = traza.paginas()
    while ruta:
        comprobar(ruta)
        url = ruta if ruta.startswith("https://") else GRAPH + ruta
        if not url.startswith(GRAPH + "/"):
            raise ValueError("URL de correo inesperada.")
        datos = solicitar(url, cabeceras={"Authorization": "Bearer " + sp.token,
                                         "Prefer": 'IdType="ImmutableId"'},
                          operacion="Lectura de correo")
        yield from datos.get("value", [])
        ruta = datos.get("@odata.nextLink")


def registrar_recepcion(db, sp, buzon, mensaje, adjunto, estado, motivo="", huella=None):
    """Confirma el resultado por adjunto sin perder los intentos fallidos."""
    from .correo_bu import resumir
    traza.evento("recepcion","Registrar adjunto",estado=estado,huella=(huella or "")[:12])
    with db:
        db.execute("""INSERT INTO recepcion_outlook
            (destino,buzon,mensaje_id,adjunto_id,nombre,recibido,sha256,estado,motivo,asunto,resumen_bu)
            VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(destino,buzon,mensaje_id,adjunto_id)
            DO UPDATE SET estado=excluded.estado,motivo=excluded.motivo,
                sha256=COALESCE(excluded.sha256,recepcion_outlook.sha256),
                asunto=COALESCE(excluded.asunto,recepcion_outlook.asunto),resumen_bu=COALESCE(excluded.resumen_bu,recepcion_outlook.resumen_bu),actualizado_en=NOW()""",
                   (clave_destino(sp), buzon, mensaje["id"], adjunto["id"],
                    adjunto.get("name") or "Sin nombre", mensaje.get("receivedDateTime"),
                    huella, estado, motivo, mensaje.get("subject"), resumir(mensaje["bodyPreview"]) if mensaje.get("bodyPreview") is not None else None))


def intervalo_dia(fecha):
    """Traduce el día natural de España a límites UTC exclusivos.

    Se usa el huso Europe/Madrid para respetar también el cambio de hora.
    La fecha es local: el comienzo se incluye y la medianoche siguiente no.
    """
    zona = ZoneInfo("Europe/Madrid")
    dia = date.fromisoformat(fecha) if fecha else datetime.now(zona).date() - timedelta(days=1)
    desde = datetime.combine(dia, time.min, tzinfo=zona).astimezone(timezone.utc)
    hasta = datetime.combine(dia + timedelta(days=1), time.min, tzinfo=zona).astimezone(timezone.utc)
    return dia.isoformat(), desde.strftime("%Y-%m-%dT%H:%M:%SZ"), hasta.strftime("%Y-%m-%dT%H:%M:%SZ")


def ya_recibido(db, sp, buzon, mensaje, adjunto, indice):
    """Consulta el estado confirmado antes de descargar otra vez los bytes.

    Solo omite una recepción satisfactoria si su objeto canónico sigue
    existiendo. Si falta un pendiente, se vuelve a descargar. Si falta un
    publicado, se informa en lugar de crear una factura definitiva duplicada.
    """
    with db:
        anterior = db.execute("""SELECT r.estado,p.item_id,c.item_id,c.estado
            FROM recepcion_outlook r
            LEFT JOIN publicaciones_sharepoint p ON p.destino=r.destino AND p.sha256=r.sha256
            LEFT JOIN cola_sharepoint c ON c.destino=r.destino AND c.sha256=r.sha256
            WHERE r.destino=? AND r.buzon=? AND r.mensaje_id=? AND r.adjunto_id=?
            AND r.estado IN ('recibido','sin_analizar')""",
            (clave_destino(sp), buzon, mensaje["id"], adjunto["id"])).fetchone()
    if not anterior:
        return None
    estado, publicado, pendiente, estado_cola = anterior
    objeto = publicado or (pendiente if estado_cola != "retirado" else None)
    if not objeto:
        return None
    try:
        indice.verificar(objeto)
    except ErrorGraph as error:
        traza.error(error)
        if error.estado != 404 or publicado:
            raise
        return None
    return estado


def recibir_buzon(db, sp, buzon, limite, max_bytes, desde=None, hasta=None, indice=None, progreso=None):
    """Procesa los últimos N mensajes de entrada, subiendo cada adjunto al recibirlo.

    Excluye imágenes incrustadas/firmas y referencias que no son archivos.
    Los archivos no PDF también se guardan en la cola, sin intentar leerlos
    como factura PDF. Un fallo de un adjunto se registra sin perder los demás.
    """
    autorizados = leer_buzones(os.getenv("MAILBOXES", ""))
    if buzon not in BUZONES or buzon not in autorizados:
        raise ValueError("El buzón no figura en las cuentas autorizadas de .env.")
    if indice is None:
        sp.carpeta_hija(sp.estados[REVISION], buzon)
    base = "/users/" + quote(buzon, safe="") + "/mailFolders/inbox/messages"
    consulta = {"$top": min(limite, 100) if limite else 100,
                "$select": "id,receivedDateTime,hasAttachments,subject,bodyPreview",
                "$orderby": "receivedDateTime desc"}
    if desde and hasta:
        consulta["$filter"] = f"receivedDateTime ge {desde} and receivedDateTime lt {hasta}"
    parametros = urlencode(consulta)
    from .reglas_correo import filtro
    reglas_bu=filtro(db,sp)
    exclusiones=reglas_bu.privadas
    resumen = {"correos": 0, "correos_excluidos_asunto": 0, "correos_sin_adjuntos": 0, "subidos": 0, "existentes": 0,
               "ya_recibidos": 0, "sin_analizar": 0, "incrustados": 0, "errores": 0}
    cabeceras = {"Authorization": "Bearer " + sp.token, "Prefer": 'IdType="ImmutableId"'}
    inicio = monotonic()
    limites = (datetime.fromisoformat(desde), datetime.fromisoformat(hasta)) if desde and hasta else None
    print(f"\nIniciando lectura de {buzon}...", flush=True)
    def notificar():
        if progreso is not None:
            resumen["segundos"] = round(monotonic() - inicio, 1)
            progreso(resumen)

    notificar()
    try:
        for mensaje in islice(paginas_correo(sp, base + "?" + parametros), limite):
            notificar()
            # Defensa adicional: incluso si Graph devolviera un registro ajeno
            # al filtro, no se descargarán sus archivos.
            if limites:
                try:
                    recibido = datetime.fromisoformat(mensaje["receivedDateTime"])
                    if recibido.tzinfo is None or not limites[0] <= recibido < limites[1]:
                        continue
                except (ValueError, KeyError, TypeError):
                    resumen["errores"] += 1
                    print("Mensaje sin fecha recibida válida: omitido.", flush=True)
                    continue
            resumen["correos"] += 1
            n = resumen["correos"]
            contador = f"{n}/{limite}" if limite else str(n)
            traza.evento("correo","Revisar correo",objeto=traza.clave(mensaje.get("id")),actual=contador)
            print(f"[{buzon}] Correo {contador} | cargados {resumen['subidos']} | existentes {resumen['existentes']} | errores {resumen['errores']}", flush=True)
            if not asunto_permitido(mensaje.get("subject"), exclusiones):
                # No listar adjuntos, descargar bytes ni registrar asuntos excluidos.
                resumen["correos_excluidos_asunto"] += 1
                print(f"  Correo omitido por política de asunto ({resumen['correos_excluidos_asunto']}).", flush=True)
                continue
            if not mensaje.get("hasAttachments"):
                resumen["correos_sin_adjuntos"] += 1
                continue
            ruta_adjuntos = base + "/" + quote(mensaje["id"], safe="") + "/attachments"
            try:
                adjuntos = list(paginas_correo(sp, ruta_adjuntos + "?" + urlencode({
                    "$select": "id,name,size,contentType,isInline"})))
            except (ValueError, RuntimeError) as error:
                traza.error(error)
                resumen["errores"] += 1
                print(f"No se pudieron listar adjuntos de un mensaje: {error}", flush=True)
                continue
            if reglas_bu.decidir(mensaje.get("subject"),adjuntos)[0]:
                resumen["correos_excluidos_asunto"] += 1
                print("Correo omitido por filtro comercial antes de descargar adjuntos.",flush=True)
                continue
            for adjunto in adjuntos:
                traza.evento("adjunto","Evaluar adjunto",objeto=traza.clave(adjunto.get("id")),correo=contador)
                notificar()
                if adjunto.get("isInline"):
                    resumen["incrustados"] += 1
                    continue
                if adjunto.get("@odata.type") != "#microsoft.graph.fileAttachment":
                    registrar_recepcion(db, sp, buzon, mensaje, adjunto, "no_descargable",
                                        "No es un archivo adjunto directo")
                    resumen["sin_analizar"] += 1
                    continue
                original = Path(adjunto.get("name") or "Adjunto").name
                nombre = nombre_adjunto_original(original)
                try:
                    if indice is not None:
                        anterior = ya_recibido(db, sp, buzon, mensaje, adjunto, indice)
                        if anterior:
                            resumen["existentes"] += 1
                            resumen["ya_recibidos"] += 1
                            if anterior == "sin_analizar":
                                resumen["sin_analizar"] += 1
                            print(f"  {nombre} → ya recibido (sin descargar)", flush=True)
                            continue
                    if int(adjunto.get("size") or 0) > max_bytes:
                        raise ValueError("El adjunto supera MAX_ATTACHMENT_MB.")
                    # El ID de ruta se deriva del mensaje/adjunto, nunca de nombres externos.
                    origen = hashlib.sha256((mensaje["id"] + "\0" + adjunto["id"]).encode()).hexdigest()
                    with TemporaryDirectory(prefix="bu-transferencia-") as temporal:
                        archivo = Path(temporal) / nombre
                        ruta = GRAPH + ruta_adjuntos + "/" + quote(adjunto["id"], safe="") + "/$value"
                        tamano = float(adjunto.get("size") or 0) / (1024*1024)
                        print(f"  Descargando {nombre} ({tamano:.2f} MB)...", flush=True)
                        descargar_archivo(ruta, archivo, cabeceras, max_bytes)
                        huella = sha256(archivo)
                        print(f"  Guardando en SharePoint: {nombre}...", flush=True)
                        opciones = {"recuperar_retirados": True}
                        if indice is not None:
                            opciones["indice"] = indice
                        resultado = registrar_entrada(db, sp, archivo, buzon, origen + "/" + nombre,
                                                      **opciones)
                        estado = "recibido" if archivo.suffix.lower() == ".pdf" else "sin_analizar"
                        registrar_recepcion(db, sp, buzon, mensaje, adjunto, estado, huella=huella)
                        resumen["existentes" if resultado == "existente" else "subidos"] += 1
                        if estado == "sin_analizar":
                            resumen["sin_analizar"] += 1
                        print(f"{buzon}: {nombre} → {resultado}", flush=True)
                except (ValueError, RuntimeError, OSError) as error:
                    traza.error(error)
                    registrar_recepcion(db, sp, buzon, mensaje, adjunto, "error", str(error))
                    resumen["errores"] += 1
                    print(f"{buzon}: error de recepción de {nombre}: {error}", flush=True)
    finally:
        notificar()
    resumen["segundos"] = round(monotonic() - inicio, 1)
    notificar()
    return resumen

# Correo BU 1

# BU reglas SQL 1
