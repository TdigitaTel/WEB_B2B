"""Doble de base de datos para las pruebas unitarias sin servidor PostgreSQL."""
import sqlite3
from app.documentos_ia.base_datos import ConexionDocumental, SQL_ANALISIS


def preparar_cache_pruebas(ruta):
    """Crea una base temporal de prueba, sin conectarse a una cuenta real."""
    db = ConexionDocumental(sqlite3.connect(ruta), str(ruta.parent), es_postgres=False)
    db.execute(SQL_ANALISIS)
    db.commit()
    return db
