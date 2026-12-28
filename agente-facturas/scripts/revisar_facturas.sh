#!/usr/bin/env bash
# Abre el informe editable en el Mac, usando exclusivamente la última ronda
# guardada. No descarga correos, no ejecuta IA y utiliza DATABASE_URL del .env.
# El puerto está publicado solo en 127.0.0.1; no se expone a la red local.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
RAIZ="$(pwd)"
if [[ "${2:-}" == "consolidado" || "${1:-}" == *facturas_consolidadas* ]]; then
    exec bash "$RAIZ/scripts/revisar_sharepoint.sh"
fi
SALIDA="${1:-facturas_emma/Analisis IA}"
[[ -d "$SALIDA" ]] || { echo "No existe la carpeta de análisis."; exit 1; }
SALIDA="$(cd "$SALIDA" && pwd -P)"
BUZON="${2:-emma@bermudezulloa.es}"
source "$RAIZ/scripts/preparar_postgres.sh"
preparar_postgres
NOMBRE="bu-facturas-revision-local"
# Una sola instancia del editor. No se toca ningún otro contenedor.
if docker container inspect "$NOMBRE" >/dev/null 2>&1; then
    docker rm -f "$NOMBRE" >/dev/null
fi
# Conserva el contenedor si se detiene, para poder consultar los registros.
docker run -d --name "$NOMBRE" -p 127.0.0.1:8765:8765 -w /workspace \
    --network "$RED_POSTGRES" -e BU_REPOSITORIO="$SALIDA" -e BU_BUZON="$BUZON" \
    --env-file <(grep -E '^DATABASE_URL=' .env) \
    -v "$RAIZ/app:/workspace/app:ro" -v "$SALIDA:/salida" \
    "$IMAGEN_FACTURAS" python -B -m app.documentos_ia.servidor_revision >/dev/null
# Espera hasta 30 segundos. Si arranca y falla, muestra los registros.
for intento in {1..60}; do
    if [[ "$(docker inspect --format '{{.State.Running}}' "$NOMBRE" 2>/dev/null || true)" != "true" ]]; then
        echo "El editor se detuvo durante el arranque:" >&2
        docker logs --tail 60 "$NOMBRE" >&2 || true
        exit 1
    fi
    if curl --noproxy '*' --silent --fail --max-time 1 http://127.0.0.1:8765/ >/dev/null; then
        echo "Informe editable: http://127.0.0.1:8765/ o http://localhost:8765/"
        if command -v open >/dev/null; then
            open http://127.0.0.1:8765/
        fi
        exit 0
    fi
    sleep 0.5
done
echo "El editor no respondió en el puerto 8765. Últimos registros:" >&2
docker logs --tail 60 "$NOMBRE" >&2 || true
echo "Comprueba también que el puerto 8765 esté disponible en el Mac." >&2
exit 1
