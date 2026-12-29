"""Arranque del contenedor con las credenciales PostgreSQL del B2B."""
import os
from urllib.parse import quote


def main():
    variables = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
    if not all(os.getenv(nombre) for nombre in variables):
        raise RuntimeError("Falta la configuración de PostgreSQL del B2B.")
    usuario = quote(os.environ["POSTGRES_USER"], safe="")
    clave = quote(os.environ["POSTGRES_PASSWORD"], safe="")
    base = quote(os.environ["POSTGRES_DB"], safe="")
    os.environ["DATABASE_URL"] = f"postgresql+psycopg://{usuario}:{clave}@db:5432/{base}"
    from .servidor_revision import main as iniciar
    iniciar()


if __name__ == "__main__":
    main()
