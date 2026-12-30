"""Protección de correo clasificado antes de extraer archivos.

EXCLUIR_ASUNTOS contiene palabras o frases separadas por punto y coma.
La comparación no distingue mayúsculas, tildes o espacios repetidos.
No se imprimen asuntos ni reglas en el registro de procesamiento.
"""
import os
import unicodedata
from urllib.parse import quote

from .sharepoint_graph import GRAPH, solicitar
from .cola_sharepoint import clave_destino


def normalizar_asunto(texto):
    """Normaliza solamente para comparar; no cambia el asunto en Outlook."""
    texto = unicodedata.normalize("NFKD", texto.casefold())
    return " ".join("".join(c for c in texto if not unicodedata.combining(c)).split())


def asuntos_excluidos():
    """Carga las frases literales de .env una vez por fase del proceso."""
    return tuple(filter(None, (normalizar_asunto(t) for t in
                               os.getenv("EXCLUIR_ASUNTOS", "").split(";"))))


def asunto_permitido(asunto, exclusiones):
    """Si el filtro está activo, un asunto no disponible nunca se autoriza."""
    if not exclusiones:
        return True
    if not isinstance(asunto, str):
        return False
    normalizado = normalizar_asunto(asunto)
    return not any(frase in normalizado for frase in exclusiones)


def consultar_asunto(sp, buzon, mensaje_id):
    """Recupera solo el asunto de un mensaje histórico, sin leer el adjunto."""
    url = (GRAPH + "/users/" + quote(buzon, safe="") + "/messages/"
           + quote(mensaje_id, safe="") + "?$select=subject")
    try:
        resultado = solicitar(url, cabeceras={"Authorization": "Bearer " + sp.token,
                                               "Prefer": 'IdType="ImmutableId"'},
                              operacion="Comprobación de asunto")
        return resultado.get("subject")
    except (ValueError, RuntimeError, OSError):
        # Si no se puede verificar el origen, no se autoriza su PDF.
        return None


def huellas_autorizadas(db, sp, exclusiones):
    """Verifica el asunto de los PDF recibidos antes de enviarlos a IA.

    Los adjuntos de una recepción anterior pueden haberse cargado antes de
    existir el filtro. Recuperamos el asunto únicamente cuando el registro
    histórico no lo contiene. Se consulta una sola vez por mensaje en la ronda.
    Si cualquier origen conocido se excluye o no se puede verificar, se bloquea
    el contenido completo por SHA, incluso si figura en ambos buzones.
    No se eliminan archivos ni se guardan asuntos confidenciales excluidos.
    """
    if not exclusiones:
        return None
    permitidas, bloqueadas = set(), set()
    asuntos = {}
    destino = clave_destino(sp)
    registros = db.execute("""SELECT sha256,buzon,mensaje_id,asunto
        FROM recepcion_outlook WHERE destino=? AND sha256 IS NOT NULL""",
                           (destino,)).fetchall()
    for huella, buzon, mensaje_id, asunto in registros:
        clave = (buzon, mensaje_id)
        if asunto is None:
            if clave not in asuntos:
                asuntos[clave] = consultar_asunto(sp, buzon, mensaje_id)
            asunto = asuntos[clave]
        if asunto_permitido(asunto, exclusiones):
            permitidas.add(huella)
            if asunto is not None:
                db.execute("""UPDATE recepcion_outlook SET asunto=?
                    WHERE destino=? AND buzon=? AND mensaje_id=? AND asunto IS NULL""",
                           (asunto, destino, buzon, mensaje_id))
        else:
            bloqueadas.add(huella)
    db.commit()
    print(f"Filtro de asuntos: {len(bloqueadas)} PDF registrados bloqueados; "
          "los archivos sin origen verificable permanecen fuera del análisis.", flush=True)
    return permitidas - bloqueadas
