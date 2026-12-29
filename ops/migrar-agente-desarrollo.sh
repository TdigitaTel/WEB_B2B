#!/usr/bin/env bash
# Importa una copia del agente en la base de desarrollo, sin tocar producción.
set -Eeuo pipefail
umask 077
origen="${1:-/root/agente-antes-migracion.dump}"
destino=webb2b-dev-db-1
imagen=pgvector/pgvector:pg17
cid=""
tmp="$(mktemp -d)"
cleanup() {
  if [[ -n "$cid" ]]; then docker rm -fv "$cid" >/dev/null 2>&1 || true; fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
[[ -s "$origen" ]] || { echo "No existe la copia: $origen" >&2; exit 1; }
docker inspect "$destino" >/dev/null
docker image inspect "$imagen" >/dev/null
# Instancia aislada, necesaria para reunir las tablas public en bu_pipeline
# sin modificar ni crear tablas en el esquema public de la base del B2B.
cid="$(docker run -d --network none -e POSTGRES_USER=bu -e POSTGRES_PASSWORD=solo_local -e POSTGRES_DB=bu_mail "$imagen")"
for _ in $(seq 1 60); do
  if docker exec "$cid" pg_isready -U bu -d bu_mail >/dev/null 2>&1; then break; fi
  sleep 1
done
docker exec "$cid" pg_isready -U bu -d bu_mail >/dev/null
docker exec -i "$cid" pg_restore -U bu -d bu_mail --no-owner --no-acl --exit-on-error < "$origen"
# Fallar si han aparecido objetos públicos nuevos que esta migración no contemple.
docker exec -i "$cid" psql -U bu -d bu_mail -v ON_ERROR_STOP=1 <<'SQL'
DO $$
BEGIN
 IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f')
            AND c.relname NOT IN ('bu_documentos_ia','bu_documentos_ia_fuentes',
              'bu_documentos_ia_materiales','bu_documentos_ia_unicos','documents','documents_id_seq'))
 THEN RAISE EXCEPTION 'La copia contiene objetos public adicionales. Revisar antes de migrar.'; END IF;
END $$;
ALTER TABLE public.bu_documentos_ia SET SCHEMA bu_pipeline;
ALTER TABLE public.bu_documentos_ia_fuentes SET SCHEMA bu_pipeline;
ALTER TABLE public.bu_documentos_ia_materiales SET SCHEMA bu_pipeline;
ALTER TABLE public.documents SET SCHEMA bu_pipeline;
ALTER VIEW public.bu_documentos_ia_unicos SET SCHEMA bu_pipeline;
SQL
docker exec "$cid" pg_dump -U bu -d bu_mail -Fc -n bu_pipeline > "$tmp/agente.dump"
test -s "$tmp/agente.dump"
# Respaldar TODA la base de desarrollo antes de cualquier escritura.
respaldo="/root/b2b-desarrollo-antes-agente-$(date +%Y%m%d-%H%M%S).dump"
[[ ! -e "$respaldo" ]] || { echo "Ya existe $respaldo" >&2; exit 1; }
docker exec "$destino" sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$respaldo"
test -s "$respaldo"
echo "Copia de desarrollo: $respaldo"
# Preparar y comprobar todo el SQL antes de iniciar la transacción.
docker exec -i "$cid" pg_restore -l < "$tmp/agente.dump" | sed -E '/^[0-9]+; [0-9]+ [0-9]+ SCHEMA - bu_pipeline /d' > "$tmp/lista"
docker cp "$tmp/lista" "$cid:/tmp/migracion-lista"
consulta="SELECT string_agg(format('SELECT %L AS tabla, count(*) AS cantidad FROM %I.%I', tablename, schemaname, tablename), ' UNION ALL ' ORDER BY tablename) FROM pg_catalog.pg_tables WHERE schemaname='bu_pipeline'"
cuentas="$(docker exec "$cid" psql -U bu -d bu_mail -Atc "$consulta")"
[[ -n "$cuentas" ]] || { echo 'No se encontraron tablas para verificar' >&2; exit 1; }
docker exec "$cid" psql -U bu -d bu_mail -Atc "$cuentas ORDER BY 1" > "$tmp/origen.count"
cat > "$tmp/migracion.sql" <<'SQL'
DO $$
BEGIN
 IF EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_class c ON c.relnamespace=n.oid WHERE n.nspname='bu_pipeline')
 OR EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_proc p ON p.pronamespace=n.oid WHERE n.nspname='bu_pipeline')
 OR EXISTS (SELECT 1 FROM pg_namespace n JOIN pg_type t ON t.typnamespace=n.oid WHERE n.nspname='bu_pipeline')
 THEN RAISE EXCEPTION 'bu_pipeline ya contiene objetos; no se modificará'; END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS bu_pipeline;
SQL
docker exec -i "$cid" pg_restore --file=- --no-owner --no-acl --exit-on-error -L /tmp/migracion-lista < "$tmp/agente.dump" >> "$tmp/migracion.sql"
# Comprobar todos los recuentos DENTRO de la misma transacción de importación.
while IFS='|' read -r tabla cantidad; do
  [[ "$tabla" =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ && "$cantidad" =~ ^[0-9]+$ ]] || { echo 'Recuento inválido' >&2; exit 1; }
  printf 'DO $verificar$ BEGIN IF (SELECT count(*) FROM bu_pipeline."%s") <> %s THEN RAISE EXCEPTION %s; END IF; END $verificar$;\n' "$tabla" "$cantidad" "'Los recuentos no coinciden'" >> "$tmp/migracion.sql"
done < "$tmp/origen.count"
# Ensayar primero el SQL exacto en la base postgres ya creada en la instancia
# aislada. No conecta a SharePoint y verifica todos los recuentos.
echo 'Probando la restauración aislada...'
docker exec -i "$cid" psql -U bu -d postgres --single-transaction -v ON_ERROR_STOP=1 < "$tmp/migracion.sql" >/dev/null
echo 'Prueba aislada correcta. Importando a desarrollo...'
# Ante cualquier error, psql revierte la transacción completa.
docker exec -i "$destino" sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction -v ON_ERROR_STOP=1' < "$tmp/migracion.sql"
echo 'Importación completa. Recuentos de todas las tablas verificados:'
cat "$tmp/origen.count"
echo 'La ejecución automática del agente no se ha activado.'
