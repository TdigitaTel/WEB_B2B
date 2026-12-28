"""Conexión documental central PostgreSQL y migración del piloto anterior.

El programa no crea bases SQLite. Lee la antigua caché, si existe, solamente
para migrar sus análisis (sin repetir llamadas a IA). Las claves SHA-256,
modelo y versión son comunes a todos los buzones. El esquema bu_pipeline
se mantiene separado de las tablas relacionales de importación a EXIT.
"""

from pathlib import Path
import hashlib
import os

SQL_ANALISIS = """CREATE TABLE IF NOT EXISTS analisis (
    sha256 TEXT NOT NULL, modelo TEXT NOT NULL, version TEXT NOT NULL,
    resultado TEXT NOT NULL, uso TEXT NOT NULL,
    PRIMARY KEY (sha256, modelo, version))"""

SQL_GUARDAR_ANALISIS = """INSERT INTO analisis (sha256,modelo,version,resultado,uso)
    VALUES (?,?,?,?,?) ON CONFLICT (sha256,modelo,version)
    DO UPDATE SET resultado=excluded.resultado, uso=excluded.uso"""


class ConexionDocumental:
    """Adapta los parámetros posicionales al controlador de PostgreSQL.

    La implementación SQLite se utiliza exclusivamente en las pruebas
    unitarias, nunca como alternativa automática en producción.
    """
    def __init__(self, conexion, repositorio, es_postgres=True):
        self.conexion = conexion
        self.repositorio = repositorio
        self.es_postgres = es_postgres

    def execute(self, sentencia, parametros=()):
        """Ejecuta SQL parametrizado; no interpola valores de los PDF."""
        if self.es_postgres:
            sentencia = sentencia.replace("?", "%s")
        return self.conexion.execute(sentencia, parametros)

    def commit(self):
        self.conexion.commit()

    def rollback(self):
        self.conexion.rollback()

    def close(self):
        self.conexion.close()

    def __enter__(self):
        return self

    def __exit__(self, tipo, valor, traza):
        if tipo is None:
            self.commit()
        else:
            self.rollback()


def migrar_cache_anterior(db, ruta: Path):
    """Importa la caché antigua una sola vez, respetando análisis más recientes.

    SQLite se abre en modo únicamente lectura. Nunca se elimina ni modifica
    la copia histórica, y la marca de migración se guarda en PostgreSQL.
    """
    if not ruta.is_file():
        return 0
    db.execute("""CREATE TABLE IF NOT EXISTS migraciones (
        repositorio TEXT PRIMARY KEY, migrado_en TEXT NOT NULL)""")
    if db.execute("SELECT repositorio FROM migraciones WHERE repositorio=?", (db.repositorio,)).fetchone():
        db.commit()
        return 0
    import sqlite3
    from .tiempos import fecha_proceso

    antigua = sqlite3.connect(ruta.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        # Una transacción: si falla, no marca la migración como completada.
        with db:
            registros = antigua.execute("SELECT sha256,modelo,version,resultado,uso FROM analisis")
            cantidad = 0
            for registro in registros:
                db.execute("""INSERT INTO analisis (sha256,modelo,version,resultado,uso)
                           VALUES (?,?,?,?,?) ON CONFLICT (sha256,modelo,version) DO NOTHING""", registro)
                cantidad += 1
            db.execute("INSERT INTO migraciones VALUES (?,?) ON CONFLICT DO NOTHING",
                       (db.repositorio, fecha_proceso()[0]))
    finally:
        antigua.close()
    print(f"Caché histórica migrada a PostgreSQL: {cantidad} análisis leídos.")
    return cantidad


def preparar_cache(ruta: Path) -> ConexionDocumental:
    """Abre PostgreSQL; falla con claridad si falta la configuración.

    `ruta` solo identifica la caché histórica y permite recuperarla de manera
    segura. BU_REPOSITORIO distingue informes de distintos grupos de PDF;
    el análisis y las revisiones por hash se comparten globalmente.
    """
    url = os.getenv("DATABASE_URL", "").strip().replace("postgresql+psycopg://", "postgresql://", 1)
    if not url.startswith(("postgresql://", "postgres://")):
        raise ValueError("Configura DATABASE_URL de PostgreSQL en .env; no se utilizará SQLite.")
    import psycopg
    conexion = psycopg.connect(url, connect_timeout=10)
    repositorio = os.getenv("BU_REPOSITORIO") or hashlib.sha256(str(ruta.parent.resolve()).encode()).hexdigest()
    db = ConexionDocumental(conexion, repositorio)
    try:
        db.execute("CREATE SCHEMA IF NOT EXISTS bu_pipeline")
        db.execute("SET search_path TO bu_pipeline")
        db.execute(SQL_ANALISIS)
        db.commit()
        migrar_cache_anterior(db, ruta)
        return db
    except Exception:
        db.close()
        raise
