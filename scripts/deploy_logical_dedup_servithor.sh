#!/usr/bin/env bash
# Despliegue P0 deduplicación lógica (sin saneamiento ni migración 0014).
# Ejecutar en SERVITHOR como usuario con acceso a docker y al repo deploy.
set -euo pipefail

DEPLOY="${DEPLOY:-/opt/rrh-sipesipe-deploy}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/municipal/rrhh_updates}"
COMPOSE_PROJECT="${COMPOSE_PROJECT:-rrhh-api-deploy}"
STAMP="$(date +%Y%m%d_%H%M%S)"
BACKUP_FILE="${BACKUP_ROOT}/rrhh_pre_logical_dedup_${STAMP}.dump"
PG_CTR="${COMPOSE_PROJECT}-postgres-1"

mkdir -p "${BACKUP_ROOT}"

echo "== 1/6 Respaldo PostgreSQL =="
docker exec "${PG_CTR}" sh -ec 'test -n "$POSTGRES_USER" && test -n "$POSTGRES_DB" && pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/pre_logical.dump'
docker cp "${PG_CTR}:/tmp/pre_logical.dump" "${BACKUP_FILE}"
test -s "${BACKUP_FILE}"
docker cp "${BACKUP_FILE}" "${PG_CTR}:/tmp/verify_logical.dump"
docker exec "${PG_CTR}" pg_restore -l /tmp/verify_logical.dump >/dev/null
echo "OK backup ${BACKUP_FILE}"

echo "== 2/6 Actualizar deploy =="
cd "${DEPLOY}"
git fetch origin main
git checkout main
git pull --ff-only origin main
test -f release.json
RELEASE="$(python3 -c "import json;print(json.load(open('release.json'))['release'])")"
echo "Release preparado: ${RELEASE}"

echo "== 3/6 Validar y desplegar imagen =="
export PYTHON_BIN="${PYTHON_BIN:-python3}"
"${DEPLOY}/scripts/validate_release.sh"
"${DEPLOY}/scripts/deploy.sh"

echo "== 4/6 Migraciones (sin 0014) =="
"${DEPLOY}/scripts/operations.py" migrate --confirm-migrations

echo "== 5/6 Auditoría lógica (solo lectura) =="
NET="$(docker inspect "${PG_CTR}" --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}' | head -1)"
API_CTR="${COMPOSE_PROJECT}-api-1"
docker exec "${API_CTR}" python -B -m app.scripts.audit_attendance_duplicates --check-logical-only

echo "== 6/6 Verificación rápida =="
docker exec "${API_CTR}" python -B -m app.scripts.deduplicate_attendance_marks | head -20
docker exec "${API_CTR}" curl -sf http://127.0.0.1:8000/health >/dev/null
echo "OK despliegue dedup lógica release=${RELEASE} backup=${BACKUP_FILE}"