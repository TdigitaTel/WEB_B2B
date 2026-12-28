#!/usr/bin/env bash
# Funciones compartidas: conexión al PostgreSQL existente de Docker Compose.
# Este archivo se carga desde los scripts del proyecto; nunca imprime .env.
preparar_postgres() {
    grep -Eq '^DATABASE_URL=.+$' .env || { echo "Falta DATABASE_URL en .env." >&2; return 1; }
    docker compose up -d --wait db
    local contenedor
    contenedor="$(docker compose ps -q db)"
    RED_POSTGRES="$(docker inspect --format '{{range $nombre, $red := .NetworkSettings.Networks}}{{println $nombre}}{{end}}' "$contenedor" | head -n 1)"
    [[ -n "$RED_POSTGRES" ]] || { echo "No se encontró la red de PostgreSQL." >&2; return 1; }
    IMAGEN_FACTURAS="bu-facturas-local-postgres"
    if ! docker image inspect "$IMAGEN_FACTURAS" >/dev/null 2>&1; then
        docker build -f "$RAIZ/scripts/Dockerfile.facturas-postgres" -t "$IMAGEN_FACTURAS" "$RAIZ/scripts"
    fi
}
