#!/usr/bin/env bash
# Copia únicamente el esquema del agente desde desarrollo a producción.
set -Eeuo pipefail
umask 077
origen=webb2b-dev-db-1
destino=web_b2b-db-1
imagen=pgvector/pgvector:pg17
tmp="$(mktemp -d)"
cid=""
cleanup() {
  if [[ -n "$cid" ]]; then docker rm -fv "$cid" >/dev/null 2>&1 || true; fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
docker inspect "$origen" "$destino" >/dev/null
docker image inspect "$imagen" >/dev/null
programacion="$(docker exec "$origen" sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT COALESCE((SELECT activa FROM bu_pipeline.configuracion_agente WHERE id = true), false)"')"
[[ "$programacion" == "f" ]] || { echo 'Desactiva primero la ejecución periódica en desarrollo.' >&2; exit 1; }
if docker top webb2b-dev-agente-facturas-1 -eo args 2>/dev/null | grep -q '[a]pp.documentos_ia.flujo_sharepoint'; then
  echo 'Hay un procesamiento en curso en desarrollo. Espera a que termine.' >&2
  exit 1
fi

docker exec "$origen" sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -n bu_pipeline' > "$tmp/agente.dump"
test -s "$tmp/agente.dump"
cid="$(docker run -d --network none -e POSTGRES_USER=bu -e POSTGRES_PASSWORD=solo_local -e POSTGRES_DB=bu_mail "$imagen")"
for _ in $(seq 1 60); do
  if docker exec "$cid" pg_isready -U bu -d bu_mail >/dev/null 2>&1; then break; fi
  sleep 1
done
docker exec "$cid" pg_isready -U bu -d bu_mail >/dev/null
docker exec -i "$cid" pg_restore -U bu -d bu_mail --no-owner --no-acl --exit-on-error < "$tmp/agente.dump"
consulta="SELECT string_agg(format('SELECT %L AS tabla, count(*) AS cantidad FROM %I.%I', tablename, schemaname, tablename), ' UNION ALL ' ORDER BY tablename) FROM pg_catalog.pg_tables WHERE schemaname='bu_pipeline'"
cuentas="$(docker exec "$cid" psql -U bu -d bu_mail -Atc "$consulta")"
[[ -n "$cuentas" ]] || { echo 'No hay tablas del agente en desarrollo.' >&2; exit 1; }
docker exec "$cid" psql -U bu -d bu_mail -Atc "$cuentas ORDER BY 1" > "$tmp/origen.count"

respaldo="/root/b2b-produccion-antes-agente-$(date +%Y%m%d-%H%M%S).dump"
[[ ! -e "$respaldo" ]] || { echo "Ya existe $respaldo" >&2; exit 1; }
docker exec "$destino" sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$respaldo"
test -s "$respaldo"
echo "Copia de seguridad de producción: $respaldo"

docker exec -i "$cid" pg_restore -l < "$tmp/agente.dump" | sed -E '/^[0-9]+; [0-9]+ [0-9]+ SCHEMA - bu_pipeline /d' > "$tmp/lista"
docker cp "$tmp/lista" "$cid:/tmp/migracion-lista" >/dev/null
cat > "$tmp/migracion.sql" <<'SQL'
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_class c ON c.relnamespace=n.oid WHERE n.nspname='bu_pipeline')
 OR EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_proc p ON p.pronamespace=n.oid WHERE n.nspname='bu_pipeline')
 OR EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_type t ON t.typnamespace=n.oid WHERE n.nspname='bu_pipeline')
 THEN RAISE EXCEPTION 'Producción ya contiene objetos en bu_pipeline; no se modificará'; END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS bu_pipeline;
SQL
docker exec -i "$cid" pg_restore --file=- --no-owner --no-acl --exit-on-error -L /tmp/migracion-lista < "$tmp/agente.dump" >> "$tmp/migracion.sql"
while IFS='|' read -r tabla cantidad; do
  [[ "$tabla" =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ && "$cantidad" =~ ^[0-9]+$ ]] || exit 1
  printf 'DO $v$ BEGIN IF (SELECT count(*) FROM bu_pipeline."%s") <> %s THEN RAISE EXCEPTION %s; END IF; END $v$;\n' "$tabla" "$cantidad" "'Los recuentos no coinciden'" >> "$tmp/migracion.sql"
done < "$tmp/origen.count"
cat >> "$tmp/migracion.sql" <<'SQL'
DO $$ BEGIN
 IF to_regclass('bu_pipeline.configuracion_agente') IS NOT NULL THEN
   UPDATE bu_pipeline.configuracion_agente SET activa = false;
 END IF;
END $$;
SQL
echo 'Comprobando la importación en una base aislada...'
docker exec -i "$cid" psql -U bu -d postgres --single-transaction -v ON_ERROR_STOP=1 < "$tmp/migracion.sql" >/dev/null
echo 'Importando el historial a producción...'
docker exec -i "$destino" sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction -v ON_ERROR_STOP=1' < "$tmp/migracion.sql" >/dev/null
echo 'Importación completa; recuentos verificados:'
cat "$tmp/origen.count"
echo 'Programación automática desactivada.'
