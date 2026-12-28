#!/usr/bin/env bash
# Editor de datos desde PostgreSQL y enlaces web a los PDF de SharePoint.
# No monta carpetas de PDF ni persiste archivos de trabajo en el Mac.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
RAIZ="$(pwd -P)"
LOGS="$HOME/Library/Logs/bu-mail-automation"
mkdir -p "$LOGS"
echo "Registros en $LOGS"
# Mantiene el identificador de las rondas consolidadas anteriores.
REPOSITORIO="$RAIZ/facturas_consolidadas/Analisis IA"
source "$RAIZ/scripts/preparar_postgres.sh"
preparar_postgres
bash "$RAIZ/scripts/configurar_buzones.sh"
NOMBRE="bu-facturas-revision-local"
if docker container inspect "$NOMBRE" >/dev/null 2>&1; then
    if [[ "${1:-}" == "--actualizar" ]]; then
        docker restart "$NOMBRE" >/dev/null
    elif [[ "$(docker inspect --format '{{.State.Running}}' "$NOMBRE")" != true ]]; then
        docker start "$NOMBRE" >/dev/null
    fi
else
docker run -d --restart unless-stopped --name "$NOMBRE" -p 127.0.0.1:8765:8765 -w /workspace -v "$LOGS:/bu-logs" -e BU_LOG_DIR=/bu-logs \
    --network "$RED_POSTGRES" -e BU_REPOSITORIO="$REPOSITORIO" -e BU_BUZON=consolidado \
    --env-file <(grep -E '^(DATABASE_URL|TENANT_ID|CLIENT_ID|CLIENT_SECRET|SHAREPOINT_SITE_ID|SHAREPOINT_LIBRARY|SHAREPOINT_FOLDER|SHAREPOINT_PUBLICAR)=' .env) \
    -v "$RAIZ/app:/workspace/app:ro" \
    "$IMAGEN_FACTURAS" python -B -m app.documentos_ia.servidor_revision >/dev/null
fi
for intento in {1..60}; do
    if [[ "$(docker inspect --format '{{.State.Running}}' "$NOMBRE" 2>/dev/null || true)" != "true" ]]; then
        docker logs --tail 60 "$NOMBRE" >&2 || true
        exit 1
    fi
    if curl --noproxy '*' --silent --fail --max-time 1 http://127.0.0.1:8765/ >/dev/null; then
        echo "Informe editable: http://127.0.0.1:8765/"
        if command -v open >/dev/null; then open http://127.0.0.1:8765/; fi
        exit 0
    fi
    sleep 0.5
done
echo "El editor no respondió; consulta docker logs $NOMBRE" >&2
exit 1
