#!/usr/bin/env bash
# BU: SharePoint es el repositorio principal.
# No se crean descargas locales. La ejecución Docker solo utiliza archivos
# temporales para el transporte y OCR; PostgreSQL conserva los datos.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
RAIZ="$(pwd -P)"
# BU detalle independiente
for opcion in "$@"; do
    case "$opcion" in
        --solo-detalle|--solo-factura) exec bash "$RAIZ/scripts/solo_detalle.sh" "$@" ;;
    esac
done

LOGS="$HOME/Library/Logs/bu-mail-automation"
mkdir -p "$LOGS"
echo "Registros en $LOGS"
SALIDA="$RAIZ/facturas_consolidadas/Analisis IA"
OPCIONES=()
ABRIR=true
SOLO_DESCARGA=false
SOLO_AUDITORIA=false
BACKUP=false
SOLO_FACTURA=""

fallar() { echo "Error: $1" >&2; exit 1; }
while [[ $# -gt 0 ]]; do
    case "$1" in
        --limite|--max-llamadas)
            [[ $# -ge 2 && "$2" =~ ^[1-9][0-9]{0,2}$ ]] && (( "$2" <= 100 )) || fallar "Indica un valor de 1 a 100"
            OPCIONES+=("$1" "$2"); shift 2 ;;
        --fecha|--hasta)
            [[ $# -ge 2 && "$2" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || fallar "Indica fecha YYYY-MM-DD"
            OPCIONES+=("$1" "$2"); shift 2 ;;
        --ayer) OPCIONES+=("$1"); shift ;;
        --solo-descarga) SOLO_DESCARGA=true; ABRIR=false; OPCIONES+=("$1"); shift ;;
        --auditar-sharepoint) SOLO_AUDITORIA=true; ABRIR=false; OPCIONES+=("$1"); shift ;;
        --sin-descarga|--sincronizar|--publicar|--sin-ia|--actualizar-enlaces|--reprocesar-pendientes) OPCIONES+=("$1"); shift ;;
        --solo-local) OPCIONES+=(--sin-descarga --sin-ia); shift ;;
        --solo-factura)
            [[ $# -ge 2 && "$2" =~ ^[A-Za-z0-9./_-]{1,40}$ ]] || fallar "Indica el número exacto de factura"
            SOLO_FACTURA="$2"; OPCIONES+=(--sin-descarga --sin-ia); shift 2 ;;
        --sharepoint) shift ;; # Compatibilidad: SharePoint ya es obligatorio.
        --no-abrir) ABRIR=false; shift ;;
        --backup) BACKUP=true; shift ;;
        -h|--help)
            echo "Uso: bash scripts/procesar_buzones.sh [--solo-detalle] [--solo-descarga|--sin-descarga|--sincronizar|--publicar|--actualizar-enlaces|--reprocesar-pendientes|--auditar-sharepoint] [--ayer|--fecha YYYY-MM-DD] [--limite N opcional por buzón] [--max-llamadas N total] [--sin-ia] [--solo-factura NUMERO] [--no-abrir] [--backup]"
            exit 0 ;;
        *) fallar "Opción desconocida: $1" ;;
    esac
done
[[ -f .env ]] || fallar "No se encuentra .env"
grep -Eq '^SHAREPOINT_PUBLICAR=true$' .env || fallar "Configura SHAREPOINT_PUBLICAR=true en .env"
command -v docker >/dev/null || fallar "Docker no está disponible"
docker info >/dev/null 2>&1 || fallar "Abre Docker Desktop"
docker image inspect bu-facturas-local >/dev/null 2>&1 || fallar "Falta la imagen bu-facturas-local"
MONTES=()
if $BACKUP && ! $SOLO_DESCARGA; then
    mkdir -p "$SALIDA"  # Solo informes/exportaciones; no PDF.
    MONTES=(-v "$SALIDA:/salida")
fi
source "$RAIZ/scripts/preparar_postgres.sh"
preparar_postgres
bash "$RAIZ/scripts/configurar_buzones.sh"
# Para las pruebas de sola recepción, nunca se carga la clave OpenAI.
VARIABLES='^(TENANT_ID|CLIENT_ID|CLIENT_SECRET|MAILBOXES|EXCLUIR_ASUNTOS|MAX_ATTACHMENT_MB|SHAREPOINT_SITE_ID|SHAREPOINT_LIBRARY|SHAREPOINT_FOLDER|DATABASE_URL|SHAREPOINT_PUBLICAR|OPENAI_MODEL)='
if ! $SOLO_DESCARGA && ! $SOLO_AUDITORIA; then
    VARIABLES='^(TENANT_ID|CLIENT_ID|CLIENT_SECRET|MAILBOXES|EXCLUIR_ASUNTOS|MAX_ATTACHMENT_MB|SHAREPOINT_SITE_ID|SHAREPOINT_LIBRARY|SHAREPOINT_FOLDER|DATABASE_URL|SHAREPOINT_PUBLICAR|OPENAI_MODEL|OPENAI_MODEL_FALLBACK|OPENAI_API_KEY)='
fi
resultado=0
docker run --rm --network "$RED_POSTGRES" -w /workspace -v "$LOGS:/bu-logs" -e BU_LOG_DIR=/bu-logs -e BU_SOLO_MARCADOS="${BU_SOLO_MARCADOS:-0}" \
    -e BU_REPOSITORIO="$SALIDA" -e BU_BUZON=consolidado -e BU_SOLO_FACTURA="$SOLO_FACTURA" \
    --env-file <(grep -E "$VARIABLES" .env) \
    -v "$RAIZ/app:/workspace/app:ro" ${MONTES[@]+"${MONTES[@]}"} \
    "$IMAGEN_FACTURAS" python -u -B -m app.documentos_ia.flujo_sharepoint ${OPCIONES[@]+"${OPCIONES[@]}"} || resultado=$?
if (( resultado != 0 )); then
    echo "La ejecución terminó con errores. El informe puede mostrar datos anteriores. Consulta el historial." >&2
fi
if [[ "$(docker inspect --format '{{.State.Running}}' bu-facturas-revision-local 2>/dev/null || true)" == true ]]; then
    docker exec bu-facturas-revision-local touch /tmp/bu-actualizar || echo "No se pudo avisar al dashboard." >&2
elif $ABRIR; then
    bash "$RAIZ/scripts/revisar_sharepoint.sh"
fi
exit "$resultado"

# BU lote 2

# BU IA escalonada 1
