"""Consolida la procedencia de adjuntos sin duplicar su contenido.

Las rutas de entrada del flujo consolidado empiezan por el buzón real.
Nunca se almacena «consolidado» como dirección de correo. El resto de la
ruta conserva el identificador de carpeta y el nombre del archivo original.
"""
from collections import defaultdict
from pathlib import PurePosixPath, Path
import os
import re

MODO_CONSOLIDADO = "consolidado"
def leer_buzones(lista):
    """Normaliza las cuentas de Microsoft 365 antes de usarlas como carpetas."""
    cuentas = []
    for entrada in lista.strip().strip('"').strip("'").split(","):
        cuenta = entrada.strip().casefold()
        if not cuenta:
            continue
        if (len(cuenta)>254 or ".." in cuenta or ".@" in cuenta or
                not re.fullmatch(r"[a-z0-9_+-][a-z0-9_.+-]*@[a-z0-9-]+(?:[.][a-z0-9-]+)+", cuenta)):
            raise ValueError("Dirección no válida en MAILBOXES. Separa las cuentas con comas.")
        if cuenta not in cuentas:
            cuentas.append(cuenta)
    if not cuentas:
        raise ValueError("Falta configurar MAILBOXES en .env.")
    return tuple(cuentas)


def buzones_configurados():
    # El editor persistente comparte con el lanzador solo las direcciones.
    directorio = os.getenv("BU_LOG_DIR")
    if directorio:
        archivo = Path(directorio)/"buzones.config"
        if archivo.is_file():
            return leer_buzones(archivo.read_text(encoding="utf-8"))
    return leer_buzones(os.getenv("MAILBOXES","emma@bermudezulloa.es,administracion@bermudezulloa.es"))


BUZONES = buzones_configurados()


def buzon_revision(cuenta, fila):
    cuentas = buzones_configurados()
    for valor in (cuenta, fila.get("buzon_origen"), str(fila.get("archivo_original") or "").split("/")[0]):
        nombre = str(valor or "").strip().casefold()
        if nombre in cuentas:
            return nombre
    candidatos = {v.strip().casefold() for v in str(fila.get("buzones_documento") or "").split("|")}
    if len(candidatos)==1 and candidatos.issubset(cuentas):
        return candidatos.pop()
    return ""


def origen_archivo(ruta, buzon):
    """Devuelve (buzón, ruta relativa al buzón), validando la entrada."""
    partes = PurePosixPath(ruta).parts
    if not partes or PurePosixPath(ruta).is_absolute() or ".." in partes:
        raise ValueError("Ruta de procedencia inválida.")
    if buzon == MODO_CONSOLIDADO:
        if len(partes) < 2 or partes[0] not in BUZONES:
            raise ValueError("El PDF no pertenece a una entrada de los buzones configurados.")
        return partes[0], str(PurePosixPath(*partes[1:]))
    return buzon, str(PurePosixPath(*partes))


def asignar_procedencias(filas, buzon):
    """Asocia todas las apariciones de una misma huella con sus cuentas."""
    cuentas = defaultdict(set)
    for fila in filas:
        cuenta, ruta = origen_archivo(fila["archivo_original"], buzon)
        fila["buzon_origen"] = cuenta
        fila["archivo_origen_buzon"] = ruta
        cuentas[fila["sha256"]].add(cuenta)
    for fila in filas:
        fila["buzones_documento"] = " | ".join(sorted(cuentas[fila["sha256"]]))
        fila["repositorio_consolidado"] = buzon == MODO_CONSOLIDADO


def documentos_unicos(filas):
    """Devuelve una fila por identidad comercial en las vistas y sus totales.

    Las versiones pendientes de comparación no generan una segunda factura.
    El CSV original y PostgreSQL conservan las extracciones de todos los PDF.
    No se oculta una fila si el representante no está presente en la vista.
    """
    huellas = {f.get("sha256") for f in filas if f.get("estado") != "Duplicado contenido"}
    return [f for f in filas if f.get("estado") != "Duplicado equivalente"
            and not (f.get("repositorio_consolidado") and f.get("estado") == "Duplicado contenido")
            and not (f.get("sha256_documento_principal")
                     and f.get("sha256_documento_principal") in huellas
                     and f.get("sha256_documento_principal") != f.get("sha256"))]
