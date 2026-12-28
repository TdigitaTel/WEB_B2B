#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
RAIZ="$(pwd -P)"
source scripts/preparar_postgres.sh
preparar_postgres
umask 077
dir="$HOME/Library/Logs/bu-mail-automation"
mkdir -p "$dir"
base="$(mktemp -d "$dir/detalle.XXXXXXXX")"
docker compose exec -T db pg_dump -Fc -U bu -d bu_mail > "$base/antes.dump"
test -s "$base/antes.dump"
echo "Copia de PostgreSQL en $base/antes.dump"
docker exec bu-facturas-revision-local python -u -B -m app.documentos_ia.reponer_bd "$@"
echo "Recarga http://127.0.0.1:8765/"
