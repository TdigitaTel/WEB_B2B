#!/usr/bin/env bash
# Diagnóstico/recuperación no destructiva de líneas desde la caché PostgreSQL.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
RAIZ="$(pwd -P)"
source "$RAIZ/scripts/preparar_postgres.sh"
preparar_postgres

APLICAR=false
if [[ "${1:-}" == "--aplicar" ]]; then APLICAR=true; shift; fi
[[ $# -eq 0 ]] || { echo "Uso: bash scripts/recuperar_detalles.sh [--aplicar]" >&2; exit 2; }

mkdir -p "$RAIZ/facturas_consolidadas/Analisis IA"
VARS="^(DATABASE_URL)="
docker run --rm --network "$RED_POSTGRES" -w /workspace \
  --env-file <(grep -E "$VARS" .env) \
  -v "$RAIZ/app:/workspace/app:ro" \
  -v "$RAIZ/scripts:/workspace/scripts:ro" \
  -v "$RAIZ/facturas_consolidadas/Analisis IA:/salida" \
  "$IMAGEN_FACTURAS" python -u -B scripts/recuperar_detalles_postgres.py \
  --informe /salida/recuperacion_detalles.csv $(if $APLICAR; then printf '%s' '--aplicar'; fi)
