"""Fecha y hora de procesamiento con zona explícita de España peninsular."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def fecha_proceso() -> tuple[str, str]:
    """Devuelve ISO 8601 con segundos y zona; no depende del reloj del navegador."""
    try:
        zona = ZoneInfo("Europe/Madrid")
        nombre = "Europe/Madrid"
    except ZoneInfoNotFoundError:
        zona = timezone.utc
        nombre = "UTC"
    return datetime.now(zona).isoformat(timespec="seconds"), nombre
