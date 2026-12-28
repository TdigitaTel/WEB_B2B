#!/usr/bin/env bash
# Comprobación de acceso y publicación manual. No lee ni cambia el correo,
# no consume tokens OpenAI y utiliza únicamente las variables del .env.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
RAIZ="$(pwd)"
MODO="${1:---comprobar}"
[[ "$MODO" == "--comprobar" || "$MODO" == "--publicar" ]] || { echo "Usa --comprobar o --publicar"; exit 1; }
[[ -f .env ]] || { echo "Falta .env"; exit 1; }
for variable in TENANT_ID CLIENT_ID CLIENT_SECRET SHAREPOINT_SITE_ID SHAREPOINT_LIBRARY SHAREPOINT_FOLDER; do
    grep -Eq "^${variable}=.+" .env || { echo "Falta $variable en .env"; exit 1; }
done
if [[ "$MODO" == "--comprobar" ]]; then
    bash "$RAIZ/scripts/utilidad_bu.sh" -v "$RAIZ/app:/workspace/app:ro" \
        -- -B -m app.documentos_ia.publicar_sharepoint --comprobar
else
    # El flujo consolidado ya no lee PDF locales. Publica desde SharePoint.
    if [[ $# -lt 2 || "$2" == *facturas_consolidadas* ]]; then
        exec bash "$RAIZ/scripts/procesar_buzones.sh" --publicar --no-abrir
    fi
    SALIDA="$2"
    [[ -d "$SALIDA" ]] || { echo "No existe la carpeta de análisis"; exit 1; }
    SALIDA="$(cd "$SALIDA" && pwd -P)"
    source "$RAIZ/scripts/preparar_postgres.sh"
    preparar_postgres
    docker run --rm --network "$RED_POSTGRES" -w /workspace \
        -e BU_REPOSITORIO="$SALIDA" \
        --env-file <(grep -E '^(TENANT_ID|CLIENT_ID|CLIENT_SECRET|SHAREPOINT_SITE_ID|SHAREPOINT_LIBRARY|SHAREPOINT_FOLDER|DATABASE_URL|SHAREPOINT_PUBLICAR)=' .env) \
        -v "$RAIZ/app:/workspace/app:ro" -v "$SALIDA:/salida:ro" \
        "$IMAGEN_FACTURAS" python -B -m app.documentos_ia.publicar_sharepoint --publicar
fi
