"""Reintento explícito y acotado de extracciones que siguen incompletas.

La ejecución normal nunca repite consultas guardadas. En modo reintento
solo se seleccionan huellas con incidencias de extracción, no documentos
clasificados ni versiones con diferencias reales que requieren decisión
humana. Una petición nueva incluye cabecera y materiales. La caché anterior
se conserva como histórico si se sustituye, y las ediciones manuales de
las líneas impiden reemplazar su tabla automáticamente.
"""

from datetime import datetime, timezone

from .estado_informe import estado_documento_informe
from .base_datos import SQL_GUARDAR_ANALISIS


def tiene_recomendaciones(fila):
    """Una propuesta visible espera decisión humana, no otra llamada de IA."""
    from .corroborar_bu import candidatos
    return bool(candidatos(fila) or any(candidatos(linea, True) for linea in fila.get("lineas_materiales") or []))


def seleccionar_reintentos(filas):
    """Selecciona cada PDF incompleto, una vez, después de las reglas locales."""
    huellas = set()
    for fila in filas:
        if tiene_recomendaciones(fila):
            continue
        if fila.get("estado") in ("Duplicado contenido", "Duplicado equivalente"):
            continue
        if fila.get("estado_versiones") == "Versiones con diferencias":
            continue
        # No repetir una extracción correcta solo porque otro PDF de la
        # misma factura esté incompleto.
        individual = dict(fila, estado_versiones="", motivo_versiones="")
        estado, _ = estado_documento_informe(individual)
        if estado in ("Pendiente", "Revisar") and fila.get("sha256"):
            huellas.add(fila["sha256"])
    return huellas


def conservar_cache(db, clave):
    """Archiva la respuesta previa y su consumo antes de actualizar la caché."""
    anterior = db.execute("SELECT resultado,uso FROM analisis WHERE sha256=? AND modelo=? AND version=?", clave).fetchone()
    if anterior:
        marca = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        archivada = (*clave[:2], clave[2] + "-historico-" + marca)
        db.execute(SQL_GUARDAR_ANALISIS, (*archivada, anterior[0], anterior[1]))


def calidad_cabecera(fila):
    """Valora identificación y campos confirmados, nunca cifras propuestas."""
    orden = {"Pendiente": 0, "Clasificado - revisar": 1, "Clasificado": 2}
    campos = ("emisor_nif", "emisor_nombre", "destinatario_nif", "destinatario_nombre",
              "numero_documento", "fecha_documento", "base_imponible", "iva", "importe_total")
    return (orden.get(fila.get("estado"), 0),
            sum(fila.get(c) not in ("", None) for c in campos))


def calidad_detalle(resultado):
    """Prioriza una tabla completa y los materiales corroborados."""
    lineas = resultado.get("lineas", [])
    return (bool(resultado.get("tabla_completa")),
            sum(l.get("estado_linea") == "Corroborada" for l in lineas),
            sum(l.get("cantidad") not in ("", None) for l in lineas),
            len(lineas))
