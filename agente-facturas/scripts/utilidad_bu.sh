#!/usr/bin/env bash
# Utilidades de lectura de la imagen original. Nunca se ejecuta app.main.
set -euo pipefail
montajes=()
while [[ "${1:-}" == -v ]]; do montajes+=(-v "$2"); shift 2; done
[[ "$1" == -- ]] || exit 2
shift
case " $* " in
  " -m app.export_attachments "*|" -B -m app.documentos_ia.publicar_sharepoint --comprobar ") ;;
  *) exit 2 ;;
esac
docker image inspect bu-mail-automation-agent >/dev/null 2>&1 || docker build -t bu-mail-automation-agent .
exec docker run --rm --env-file <(grep -E '^(TENANT_ID|CLIENT_ID|CLIENT_SECRET|MAILBOXES|EXCLUIR_ASUNTOS|MAX_ATTACHMENT_MB|SHAREPOINT_SITE_ID|SHAREPOINT_LIBRARY|SHAREPOINT_FOLDER|SHAREPOINT_PUBLICAR)=' .env) "${montajes[@]}" --entrypoint python bu-mail-automation-agent "$@"
