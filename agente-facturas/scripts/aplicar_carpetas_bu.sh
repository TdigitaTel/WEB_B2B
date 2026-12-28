#!/usr/bin/env bash
# Aplicar el cambio del servidor una vez y conciliar los datos ya guardados.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if docker ps --no-trunc --format '{{.Command}}' | grep -F 'app.documentos_ia.flujo_sharepoint' >/dev/null; then
    echo "Hay un procesamiento activo. Espera al cierre antes de aplicar esta actualización."
    exit 1
fi
if curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8765/estado-sincronizacion 2>/dev/null | grep -Eq '"en_curso":[[:space:]]*true'; then
    echo "Espera a que termine la sincronización del dashboard."
    exit 1
fi
bash scripts/revisar_sharepoint.sh --actualizar
bash scripts/procesar_buzones.sh --sincronizar --no-abrir
