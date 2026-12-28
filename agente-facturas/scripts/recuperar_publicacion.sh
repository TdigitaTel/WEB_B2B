#!/usr/bin/env bash
# Instalación única. Solo publica la ronda guardada, sin Outlook ni análisis.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
grep -qx 'SHAREPOINT_PUBLICAR=true' .env || { echo "Publicación deshabilitada."; exit 1; }
docker image inspect bu-facturas-local >/dev/null
bash scripts/revisar_sharepoint.sh --actualizar
curl --noproxy '*' -fsS http://127.0.0.1:8765/version-informe >/dev/null || { echo "El editor no ha cargado la actualización"; exit 1; }
echo "Publicando datos guardados y verificando las carpetas reales de SharePoint"
bash scripts/procesar_buzones.sh --sincronizar --no-abrir
