#!/usr/bin/env bash
# Muestra el registro más reciente sin conexión al servicio.
set -eu
directorio="$HOME/Library/Logs/bu-mail-automation"
mkdir -p "$directorio"
cd "$directorio"
shopt -s nullglob
ultimo=""
while true; do
    for archivo in ./*.jsonl; do
        if [[ -z "$ultimo" || "$archivo" -nt "$ultimo" ]]; then
            ultimo="$archivo"
        fi
    done
    [[ -z "$ultimo" ]] || break
    if [[ "${1:-}" != --vivo ]]; then
        echo "Todavía no hay registros en $directorio."
        echo "Se crean al procesar o sincronizar con la versión actualizada. Las ejecuciones anteriores no se registran aquí."
        exit 0
    fi
    if [[ -z "${avisado:-}" ]]; then
        echo "Esperando el primer registro en $directorio. Ctrl+C para salir."
        avisado=1
    fi
    sleep 1
done
echo "$PWD/$ultimo"
case "${1:-}" in
  --vivo) tail -n 15 -f "$ultimo" ;;
  --todo) cat "$ultimo" ;;
  *) grep -E '"evento": "(inicio|historial|fase|alerta|error|reintento|espera|resultado|resumen|fin)"' "$ultimo" || [[ $? == 1 ]] ;;
esac
