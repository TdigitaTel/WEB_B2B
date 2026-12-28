#!/usr/bin/env bash
# =============================================================================
# BU MAIL AUTOMATION - Ejecución manual de todo el flujo documental.
#
# 1. Descarga los adjuntos de los últimos correos del buzón indicado.
# 2. Analiza las cabeceras, clasifica y copia los PDF por categoría/empresa.
# 3. Extrae materiales, cantidades y referencias de pedido de compra BU.
# 4. Genera el informe HTML, Excel, CSV y el resumen de consumo.
# 5. Registra datos y revisiones en PostgreSQL.
#
# Cada etapa tiene su propio módulo Python. Este archivo solamente las
# coordina mediante las imágenes Docker existentes y utiliza el .env actual.
# No inicia una tarea periódica ni escribe en Outlook o EXIT.
# La publicación en SharePoint es optativa mediante --sharepoint.
#
# Ejemplos:
#   bash scripts/procesar_buzon.sh --limite 10
#   bash scripts/procesar_buzon.sh --solo-local
#   bash scripts/procesar_buzon.sh --sin-descarga --max-llamadas 11
# =============================================================================

set -euo pipefail

# Trabaja desde la raíz incluso si se invoca desde otro directorio.
cd "$(dirname "${BASH_SOURCE[0]}")/.."
RAIZ="$(pwd)"

# Valores predeterminados del piloto de Emma: mantenemos las carpetas actuales.
BUZON="emma@bermudezulloa.es"
LIMITE=10
MAX_LLAMADAS=30
DESCARGAS=""
SALIDA=""
DESCARGAR=true
SOLO_LOCAL=false
REGISTRAR_POSTGRES=true
ABRIR_INFORME=true
PUBLICAR_SHAREPOINT=false

mostrar_ayuda() {
    # Muestra los parámetros sin leer ni imprimir credenciales.
    cat <<'AYUDA'
Uso: bash scripts/procesar_buzon.sh [opciones]
  --limite N             Últimos N correos (por defecto 10).
  --max-llamadas N       Máximo de solicitudes OpenAI total (por defecto 30).
  --buzon EMAIL          Buzón autorizado (por defecto Emma).
  --descargas RUTA       Carpeta de adjuntos.
  --salida RUTA          Carpeta de análisis.
  --sin-descarga         Procesa los PDF que ya están en el Mac.
  --solo-local           Sin descarga ni llamadas a OpenAI; usa PostgreSQL.
  --postgres             PostgreSQL se utiliza siempre (opción compatible).
  --sharepoint           Publica los PDF clasificados de proveedores al finalizar.
  --no-abrir             No abre el HTML automáticamente al terminar.
  -h, --help             Muestra esta ayuda.

Para otro buzón se deben indicar las dos rutas, para no mezclar con Emma.
Las rutas relativas se interpretan desde la raíz del proyecto.
AYUDA
}

fallar() {
    # Termina antes de comenzar otra etapa si hay un error de configuración.
    printf 'Error: %s\n' "$1" >&2
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --buzon|--limite|--max-llamadas|--descargas|--salida)
            [[ $# -ge 2 && "$2" != --* && -n "$2" ]] || fallar "Falta valor para $1"
            case "$1" in
                --buzon) BUZON="$2" ;;
                --limite) LIMITE="$2" ;;
                --max-llamadas) MAX_LLAMADAS="$2" ;;
                --descargas) DESCARGAS="$2" ;;
                --salida) SALIDA="$2" ;;
            esac
            shift 2 ;;
        --solo-local) SOLO_LOCAL=true; DESCARGAR=false; shift ;;
        --sin-descarga) DESCARGAR=false; shift ;;
        --postgres) REGISTRAR_POSTGRES=true; shift ;;
        --sharepoint) PUBLICAR_SHAREPOINT=true; shift ;;
        --no-abrir) ABRIR_INFORME=false; shift ;;
        -h|--help) mostrar_ayuda; exit 0 ;;
        *) fallar "Opción desconocida: $1" ;;
    esac
done

# Valida todos los parámetros antes de consultar Microsoft u OpenAI.
[[ "$LIMITE" =~ ^[1-9][0-9]{0,2}$ ]] && (( LIMITE <= 100 )) || fallar "El límite debe estar entre 1 y 100"
[[ "$MAX_LLAMADAS" =~ ^[1-9][0-9]{0,2}$ ]] && (( MAX_LLAMADAS <= 100 )) || fallar "Las llamadas deben estar entre 1 y 100"
[[ "$BUZON" == *@* ]] || fallar "Indica una dirección de correo válida"
if [[ "$BUZON" != "emma@bermudezulloa.es" ]]; then
    [[ -n "$DESCARGAS" && -n "$SALIDA" ]] || fallar "Para otro buzón indica --descargas y --salida"
fi

DESCARGAS="${DESCARGAS:-descargas_emma}"
SALIDA="${SALIDA:-facturas_emma/Analisis IA}"
[[ -f .env ]] || fallar "No se encuentra el archivo .env"
if $PUBLICAR_SHAREPOINT; then
    ! $SOLO_LOCAL || fallar "No se permite SharePoint con --solo-local"
    grep -Eq '^SHAREPOINT_PUBLICAR=true$' .env || fallar "Falta SHAREPOINT_PUBLICAR=true en .env"
fi
[[ -f app/documentos_ia/pipeline.py ]] || fallar "Faltan los módulos de clasificación"
if $DESCARGAR; then
    [[ -f app/export_attachments.py ]] || fallar "Falta app/export_attachments.py (descarga de adjuntos)"
fi
if ! $SOLO_LOCAL; then
    grep -Eq '^OPENAI_API_KEY=.+$' .env || fallar "Falta OPENAI_API_KEY en .env"
fi
command -v docker >/dev/null || fallar "Docker no está disponible"
docker info >/dev/null 2>&1 || fallar "Abre Docker Desktop antes de ejecutar"
docker image inspect bu-facturas-local >/dev/null 2>&1 || fallar "No existe la imagen bu-facturas-local"

if $DESCARGAR; then
    mkdir -p "$DESCARGAS"
else
    [[ -d "$DESCARGAS" ]] || fallar "No existe la carpeta de adjuntos"
fi
mkdir -p "$SALIDA"
# Convierte las rutas en absolutas para pasarlas a Docker.
DESCARGAS="$(cd "$DESCARGAS" && pwd -P)"
SALIDA="$(cd "$SALIDA" && pwd -P)"
if [[ "$DESCARGAS" == "$SALIDA" || "$SALIDA" == "$DESCARGAS/"* || "$DESCARGAS" == "$SALIDA/"* ]]; then
    fallar "Las carpetas de entrada y salida deben ser distintas y no estar anidadas"
fi

# PostgreSQL es obligatorio para la caché, la revisión y los datos.
source "$RAIZ/scripts/preparar_postgres.sh"
preparar_postgres

# Cierra el editor anterior antes de escribir en la misma base de datos.
if docker container inspect bu-facturas-revision-local >/dev/null 2>&1; then
    docker rm -f bu-facturas-revision-local >/dev/null
fi

# ETAPA 1: Microsoft Graph (solo lectura).
# Se monta el código del repositorio para utilizar su última versión.
if $DESCARGAR; then
    printf '\n[1/4] Descargando adjuntos de %s (últimos %s correos)\n' "$BUZON" "$LIMITE"
    bash "$RAIZ/scripts/utilidad_bu.sh" \
        -v "$RAIZ/app:/workspace/app:ro" \
        -v "$DESCARGAS:/export" \
        -- \
        -m app.export_attachments --mailbox "$BUZON" --output /export --limit "$LIMITE"
else
    printf '\n[1/4] Descarga omitida. Se conservan los adjuntos actuales.\n'
fi

# ETAPAS 2 Y 3: cabeceras, archivo local, materiales, pedidos e informes.
# El contenedor recibe DATABASE_URL, pero nunca el secreto de Graph.
# En modo solo local no recibe la clave de OpenAI y solo consulta PostgreSQL.
printf '\n[2/4] Clasificando PDF y extrayendo datos estructurados\n'
if $SOLO_LOCAL; then
    docker run --rm --network "$RED_POSTGRES" -w /workspace \
        -e BU_REPOSITORIO="$SALIDA" -e BU_BUZON="$BUZON" \
        --env-file <(grep -E '^(OPENAI_MODEL|DATABASE_URL)=' .env) \
        -v "$RAIZ/app:/workspace/app:ro" \
        -v "$DESCARGAS:/entrada:ro" \
        -v "$SALIDA:/salida" \
        "$IMAGEN_FACTURAS" python -B -m app.clasificar_documentos_ia \
        --pdf-visual --solo-local --max-llamadas "$MAX_LLAMADAS"
else
    docker run --rm --network "$RED_POSTGRES" -w /workspace \
        -e BU_REPOSITORIO="$SALIDA" -e BU_BUZON="$BUZON" \
        --env-file <(grep -E '^(OPENAI_API_KEY|OPENAI_MODEL|DATABASE_URL)=' .env) \
        -v "$RAIZ/app:/workspace/app:ro" \
        -v "$DESCARGAS:/entrada:ro" \
        -v "$SALIDA:/salida" \
        "$IMAGEN_FACTURAS" python -B -m app.clasificar_documentos_ia \
        --pdf-visual --detalle-materiales --max-llamadas "$MAX_LLAMADAS"
fi
printf '\n[3/4] Informe y Excel generados en %s\n' "$SALIDA"

# La etapa de análisis guarda cabeceras, materiales y auditoría en PostgreSQL.
printf '\n[4/4] Datos guardados en PostgreSQL.\n'

# La publicación utiliza la ronda de PostgreSQL recién guardada y sus PDF.
# Si SharePoint falla, el informe local y los datos permanecen disponibles.
if $PUBLICAR_SHAREPOINT; then
    if ! bash "$RAIZ/scripts/sharepoint_facturas.sh" --publicar "$SALIDA"; then
        printf 'SharePoint no terminó correctamente. Conservamos todos los resultados locales.\n' >&2
        exit 1
    fi
fi

# Abre el informe directamente en el navegador predeterminado del Mac.
INFORME="$SALIDA/informe_procesamiento.html"
printf '\nProceso terminado. Informe:\n%s\n' "$INFORME"
if $ABRIR_INFORME; then
    # El informe interactivo guarda las decisiones en PostgreSQL y actualiza Excel.
    # Si el puerto no está disponible, conservamos el informe HTML generado.
    if ! bash "$RAIZ/scripts/revisar_facturas.sh" "$SALIDA" "$BUZON"; then
        printf 'Editor no disponible; el informe estático sigue guardado.\n' >&2
        if command -v open >/dev/null; then open "$INFORME"; fi
    fi
fi
