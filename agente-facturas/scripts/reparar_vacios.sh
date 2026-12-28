#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
python3 scripts/instalar_detalle.py
rc=0
bash scripts/solo_detalle.sh --solo-detalle --desde-pdf || rc=$?
if [[ "$rc" != 0 && "$rc" != 3 ]]; then exit "$rc"; fi
echo "Actualizando el visor y conciliando las carpetas de SharePoint"
bash scripts/revisar_sharepoint.sh --actualizar
bash scripts/procesar_buzones.sh --sincronizar
if [[ "$rc" == 3 ]]; then echo "Hay documentos pendientes. Consulta el registro de detalle."; fi
exit "$rc"
