"""Archivo de PDF y almacenamiento PostgreSQL.

Calcula huellas SHA-256, evita duplicar el mismo contenido y guarda los
análisis por versión. Conserva los originales y clasifica copias.
"""

from __future__ import annotations

from pathlib import Path
import hashlib
import re
import shutil

from .configuracion import CARPETAS
from .base_datos import preparar_cache


def sha256(ruta: Path) -> str:
    """Calcula SHA-256 sin cargar de golpe archivos grandes en memoria."""
    with ruta.open("rb") as archivo:
        return hashlib.file_digest(archivo, "sha256").hexdigest()


def nombre_seguro(nombre: str) -> str:
    """Devuelve un componente de ruta compatible, sin separadores ni controles."""
    nombre = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", str(nombre))
    return nombre.strip(" .")[:100] or "Sin identificar"


def nombre_adjunto_original(nombre):
    """Mantiene el nombre y la extensión; solo adapta caracteres no admitidos."""
    limpio = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", Path(str(nombre)).name).strip(" .")
    if len(limpio) > 255:
        ruta = Path(limpio)
        limpio = ruta.stem[:255-len(ruta.suffix)] + ruta.suffix if len(ruta.suffix) < 255 else limpio[:255]
    return limpio or "Adjunto"


def destino_documento(salida: Path, archivo: Path, fila: dict, huella: str) -> Path:
    """Construye la ruta definitiva según tipo, dirección, proveedor y año.

    Los documentos con campos esenciales incompletos van a pendientes. Los
    propios se agrupan por destinatario. Usa nombre original + hash para
    otros/pendientes; usa número y fecha para clasificados.
    """
    clase = fila.get("clasificacion", "pendiente")
    if fila.get("estado") == "Pendiente":
        clase = "pendiente"
    carpeta = salida / CARPETAS[clase]
    if fila.get("clasificacion")=="otro" or fila.get("clasificacion_manual")=="otro":
        return carpeta / nombre_adjunto_original(archivo.name)
    if clase=="pendiente":
        return carpeta / f"{nombre_seguro(archivo.stem)}_{huella[:12]}.pdf"
    if clase.endswith("_proveedor"):
        nombre, nif = fila["emisor_nombre"], fila["emisor_nif"]
    else:
        nombre, nif = fila["destinatario_nombre"], fila["destinatario_nif"]
    # Reutiliza carpeta existente por NIF aunque cambie ligeramente el nombre.
    carpeta_entidad = None
    if nif and carpeta.exists():
        coincidencias = [p for p in carpeta.iterdir() if p.is_dir() and p.name.endswith(" - " + nif)]
        if len(coincidencias) == 1:
            carpeta_entidad = coincidencias[0]
    if carpeta_entidad is None:
        carpeta_entidad = carpeta / nombre_seguro((nombre + " - " + nif) if nombre and nif else (nombre or nif))
    return (carpeta_entidad / fila["fecha_documento"][:4]
            / (nombre_seguro(fila["numero_documento"]) + "_" + fila["fecha_documento"] + ".pdf"))


def archivar(salida: Path, original: Path, fila: dict, huella: str,
             copias: dict[str, Path]) -> Path:
    """Copia el PDF sin sobrescribir ni modificar el original.

    Si el mismo contenido ya existe, reutiliza la copia. Si cambia la
    clasificación tras un reanálisis, mueve SOLO la copia en el árbol generado.
    Una colisión de nombre conserva otra copia; los datos se comparan después.
    """
    destino = destino_documento(salida, original, fila, huella)
    if destino.exists() and sha256(destino) != huella:
        # La coincidencia del nombre no implica una factura incorrecta.
        # Mantiene las dos versiones hasta comparar cabeceras y materiales.
        if fila.get("clasificacion")=="otro" or fila.get("clasificacion_manual")=="otro":
            destino=destino.parent / ("Coincidencia "+huella[:16]) / destino.name
        else:
            destino = destino.with_name(f"{destino.stem}_{huella}.pdf")
    if destino.exists() and sha256(destino) != huella:
        raise ValueError("Colisión en ruta de revisión; no se sobrescribe")
    anterior = copias.get(huella)
    if anterior and anterior.exists():
        if (anterior != destino and not destino.exists()
                and any(anterior.is_relative_to(salida / nombre) for nombre in CARPETAS.values())):
            destino.parent.mkdir(parents=True, exist_ok=True)
            anterior.rename(destino)
            copias[huella] = destino
            return destino
        return anterior
    destino.parent.mkdir(parents=True, exist_ok=True)
    if not destino.exists():
        # Copia exclusiva; evita sobreescritura y borra solo una copia parcial propia.
        try:
            with original.open("rb") as entrada, destino.open("xb") as copia:
                shutil.copyfileobj(entrada, copia)
        except FileExistsError:
            raise
        except Exception:
            destino.unlink(missing_ok=True)
            raise
    copias[huella] = destino
    return destino
