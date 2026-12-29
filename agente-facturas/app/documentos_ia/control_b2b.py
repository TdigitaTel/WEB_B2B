"""Ejecución manual y programación desactivada por defecto para B2B."""
from datetime import date
import os
from pathlib import Path
import subprocess
import sys
import threading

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
        db.execute("INSERT INTO bu_pipeline.configuracion_agente(id) VALUES (true) ON CONFLICT DO NOTHING")


def estado():
    with conexion() as db:
        row = db.execute("SELECT activa, intervalo_minutos, ultima_ejecucion FROM bu_pipeline.configuracion_agente WHERE id=true").fetchone()
    if row is None:
        raise ValueError("Falta la configuración del agente.")
    with _lock:
        en_curso = _proceso is not None and _proceso.poll() is None
        codigo = _proceso.poll() if _proceso is not None else None
        error = _error
    return {"activa": row[0], "intervalo_minutos": row[1],
            "ultima_ejecucion": row[2].isoformat() if row[2] else None,
            "en_curso": en_curso, "ultimo_codigo": codigo,
            "error": error, "servicio_configurado": os.getenv("SHAREPOINT_PUBLICAR", "").lower() == "true"}


def programar(activa, intervalo):
    if type(activa) is not bool or not 5 <= intervalo <= 10080:
        raise ValueError("El intervalo debe estar entre 5 minutos y 7 días.")
    with conexion() as db:
        db.execute("UPDATE bu_pipeline.configuracion_agente SET activa=%s, intervalo_minutos=%s WHERE id=true", (activa, intervalo))
    return estado()


def ejecutar(fecha=None, automatico=False):
    global _proceso, _error
    if automatico:
        with conexion() as db:
            row = db.execute("SELECT activa FROM bu_pipeline.configuracion_agente WHERE id=true").fetchone()
        if not row or not row[0]:
            return False
    if os.getenv("SHAREPOINT_PUBLICAR", "").lower() != "true":
        if automatico:
            return False
        raise ValueError("El procesamiento está desactivado en la configuración del servidor.")
    if fecha:
        date.fromisoformat(fecha)
    with _lock:
        if _proceso is not None and _proceso.poll() is None:
            raise ValueError("Ya hay un procesamiento en curso.")
        with conexion() as db:
            if automatico:
                row = db.execute("""UPDATE bu_pipeline.configuracion_agente SET ultima_ejecucion=now()
                    WHERE id=true AND activa=true AND (ultima_ejecucion IS NULL OR
                    ultima_ejecucion + intervalo_minutos * interval '1 minute' <= now()) RETURNING id""").fetchone()
                if not row:
                    return False
            else:
                db.execute("UPDATE bu_pipeline.configuracion_agente SET ultima_ejecucion=now() WHERE id=true")
        salida = Path("/salida")
        salida.mkdir(parents=True, exist_ok=True)
        args = [sys.executable, "-m", "app.documentos_ia.flujo_sharepoint"]
        if fecha:
            args += ["--fecha", fecha]
        try:
            with (salida / "ejecucion-agente.log").open("ab") as log:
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
