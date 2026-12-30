"""Ejecución manual y programación desactivada por defecto para B2B."""
from datetime import date
import os
from pathlib import Path
import subprocess
import sys
import threading
from uuid import uuid4

import psycopg

_lock = threading.Lock()
_proceso = None
_error = None


def conexion():
    url = os.environ.get("DATABASE_URL", "").replace("postgresql+psycopg://", "postgresql://", 1)
    if not url.startswith(("postgresql://", "postgres://")):
        raise ValueError("Falta la conexión PostgreSQL del agente.")
    return psycopg.connect(url, connect_timeout=10)


def preparar():
    with conexion() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS bu_pipeline.configuracion_agente (
            id boolean PRIMARY KEY DEFAULT true CHECK (id),
            activa boolean NOT NULL DEFAULT false,
            intervalo_minutos integer NOT NULL DEFAULT 60 CHECK (intervalo_minutos BETWEEN 5 AND 10080),
            ultima_ejecucion timestamptz)""")
        db.execute("ALTER TABLE bu_pipeline.configuracion_agente ADD COLUMN IF NOT EXISTS fecha_desde date")
        db.execute("ALTER TABLE bu_pipeline.configuracion_agente ADD COLUMN IF NOT EXISTS fecha_hasta date")
        db.execute("INSERT INTO bu_pipeline.configuracion_agente(id) VALUES (true) ON CONFLICT DO NOTHING")


def estado():
    with conexion() as db:
        row = db.execute("SELECT activa, intervalo_minutos, ultima_ejecucion, fecha_desde, fecha_hasta FROM bu_pipeline.configuracion_agente WHERE id=true").fetchone()
    if row is None:
        raise ValueError("Falta la configuración del agente.")
    with _lock:
        en_curso = _proceso is not None and _proceso.poll() is None
        codigo = _proceso.poll() if _proceso is not None else None
        error = _error
    return {"activa": row[0], "intervalo_minutos": row[1],
            "ultima_ejecucion": row[2].isoformat() if row[2] else None,
            "fecha_desde": row[3].isoformat() if row[3] else None,
            "fecha_hasta": row[4].isoformat() if row[4] else None,
            "en_curso": en_curso, "ultimo_codigo": codigo,
            "error": error, "servicio_configurado": os.getenv("SHAREPOINT_PUBLICAR", "").lower() == "true"}


def validar_fechas(desde, hasta, obligatorio=False):
    if not desde and not hasta and not obligatorio:
        return None, None
    if not desde or not hasta:
        raise ValueError("Indica las dos fechas del rango.")
    try:
        inicio, fin = date.fromisoformat(desde), date.fromisoformat(hasta)
    except (ValueError, TypeError) as error:
        raise ValueError("Indica fechas válidas.") from error
    if inicio.isoformat() != desde or fin.isoformat() != hasta or inicio > fin:
        raise ValueError("La fecha desde debe ser anterior o igual a la fecha hasta.")
    return inicio, fin


def programar(activa, intervalo, desde=None, hasta=None):
    if type(activa) is not bool or not 5 <= intervalo <= 10080:
        raise ValueError("El intervalo debe estar entre 5 minutos y 7 días.")
    inicio, fin = validar_fechas(desde, hasta, obligatorio=activa)
    with conexion() as db:
        db.execute("""UPDATE bu_pipeline.configuracion_agente
            SET activa=%s, intervalo_minutos=%s, fecha_desde=%s, fecha_hasta=%s WHERE id=true""",
            (activa, intervalo, inicio, fin))
    return estado()


def preparar_registro(salida):
    """Archiva la ejecución anterior antes de iniciar un registro nuevo."""
    registro = salida / "ejecucion-agente.log"
    if registro.is_file():
        historial = salida / "historial_registros"
        historial.mkdir(parents=True, exist_ok=True)
        registro.replace(historial / f"ejecucion-{uuid4().hex}.log")
    return registro


def ejecutar(fecha=None, hasta=None, automatico=False):
    global _proceso, _error
    if os.getenv("SHAREPOINT_PUBLICAR", "").lower() != "true":
        if automatico:
            return False
        raise ValueError("El procesamiento está desactivado en la configuración del servidor.")
    if not automatico:
        validar_fechas(fecha, hasta)
    with _lock:
        if _proceso is not None and _proceso.poll() is None:
            if automatico:
                return False
            raise ValueError("Ya hay un procesamiento en curso.")
        with conexion() as db:
            if automatico:
                row = db.execute("""UPDATE bu_pipeline.configuracion_agente SET ultima_ejecucion=now()
                    WHERE id=true AND activa=true AND fecha_desde IS NOT NULL AND fecha_hasta IS NOT NULL
                    AND (ultima_ejecucion IS NULL OR
                    ultima_ejecucion + intervalo_minutos * interval '1 minute' <= now())
                    RETURNING fecha_desde, fecha_hasta""").fetchone()
                if not row:
                    return False
                fecha, hasta = row[0].isoformat(), row[1].isoformat()
            else:
                db.execute("UPDATE bu_pipeline.configuracion_agente SET ultima_ejecucion=now() WHERE id=true")
        salida = Path("/salida")
        salida.mkdir(parents=True, exist_ok=True)
        args = [sys.executable, "-m", "app.documentos_ia.flujo_sharepoint"]
        if fecha:
            args += ["--fecha", fecha, "--hasta", hasta]
        try:
            registro = preparar_registro(salida)
            with registro.open("wb") as log:
                _proceso = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, close_fds=True)
            proceso = _proceso
            def notificar_fin():
                proceso.wait()
                Path("/tmp/bu-actualizar").touch()
            threading.Thread(target=notificar_fin, name="fin-procesamiento", daemon=True).start()
            _error = None
        except OSError:
            _error = "No se pudo iniciar el procesamiento."
            raise ValueError(_error)
    return True


def iniciar_programador():
    def ciclo():
        while True:
            try:
                ejecutar(automatico=True)
            except Exception as error:
                # El historial detallado se consulta por la interfaz; no se imprimen credenciales.
                print(f"Programación del agente: {type(error).__name__}", flush=True)
            threading.Event().wait(30)
    threading.Thread(target=ciclo, name="programador-documental", daemon=True).start()
