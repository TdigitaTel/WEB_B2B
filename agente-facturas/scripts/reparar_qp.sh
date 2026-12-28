#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
RAIZ="$(pwd -P)"
python3 scripts/instalar_qp.py
source scripts/preparar_postgres.sh
preparar_postgres
umask 077
dir="$HOME/Library/Logs/bu-mail-automation"
mkdir -p "$dir"
base="$(mktemp -d "$dir/detalle.XXXXXXXX")"
docker compose exec -T db pg_dump -Fc -U bu -d bu_mail > "$base/antes.dump"
test -s "$base/antes.dump"
echo "Copia y registro en $base"
rc=0
docker run --rm --network "$RED_POSTGRES" -w /workspace \
  -e BU_REPOSITORIO="$RAIZ/facturas_consolidadas/Analisis IA" \
  --env-file <(grep -E '^(TENANT_ID|CLIENT_ID|CLIENT_SECRET|SHAREPOINT_SITE_ID|SHAREPOINT_LIBRARY|SHAREPOINT_FOLDER|DATABASE_URL|SHAREPOINT_PUBLICAR)=' .env) \
  -v "$RAIZ/app:/workspace/app:ro" "$IMAGEN_FACTURAS" \
  python -u -B -m app.documentos_ia.productos_qp "${1:-51.986}" 2>&1 | tee "$base/detalle.log" || rc=$?
if [[ "$rc" == 0 || "$rc" == 3 ]]; then
  if [[ "$(docker inspect --format '{{.State.Running}}' bu-facturas-revision-local 2>/dev/null || true)" == true ]]; then
    docker exec bu-facturas-revision-local python -B -m app.documentos_ia.solo_detalle --informe
    echo "Recarga http://127.0.0.1:8765/"
  else
    echo "Visor apagado. Para abrirlo usa bash scripts/revisar_sharepoint.sh"
  fi
fi
exit "$rc"
