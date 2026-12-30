#!/usr/bin/env bash
# Compartir solamente la lista de buzones con el editor, sin exponer el .env.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
destino="$HOME/Library/Logs/bu-mail-automation"
mkdir -p "$destino"
umask 077
temporal=$(mktemp "$destino/.cuentas.XXXXXX")
trap 'rm -f "$temporal"' EXIT
awk '/^MAILBOXES=/{sub(/^MAILBOXES=/,""); print; n++} END{if(n!=1)exit 1}' .env >"$temporal" || { echo "Comprueba MAILBOXES en .env"; exit 1; }
python3 - "$temporal" <<'PY'
from pathlib import Path
import sys
from app.documentos_ia.procedencia import leer_buzones
ruta=Path(sys.argv[1])
cuentas=leer_buzones(ruta.read_text())
ruta.write_text(",".join(cuentas))
print("Buzones configurados:",", ".join(cuentas))
PY
mv -f "$temporal" "$destino/buzones.config"
