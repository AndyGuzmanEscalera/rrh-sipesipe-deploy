#!/usr/bin/env bash
# P0: sync biométrica (advisory lock sin NUL). Despliegue manual en SERVITHOR.
set -euo pipefail

DEPLOY="${DEPLOY:-/opt/rrh-sipesipe-deploy}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/municipal/rrhh_updates}"
COMPOSE_PROJECT="${COMPOSE_PROJECT:-rrhh-api-deploy}"
STAMP="$(date +%Y%m%d_%H%M%S)"
BACKUP_FILE="${BACKUP_ROOT}/rrhh_pre_p0_biometric_${STAMP}.dump"
PG_CTR="${COMPOSE_PROJECT}-postgres-1"
API_CTR="${COMPOSE_PROJECT}-api-1"
WORKER_CTR="${COMPOSE_PROJECT}-biometric-worker-1"

mkdir -p "${BACKUP_ROOT}"

echo "== 1/5 Respaldo PostgreSQL =="
docker exec "${PG_CTR}" sh -ec 'test -n "$POSTGRES_USER" && test -n "$POSTGRES_DB" && pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/pre_p0_biometric.dump'
docker cp "${PG_CTR}:/tmp/pre_p0_biometric.dump" "${BACKUP_FILE}"
test -s "${BACKUP_FILE}"
echo "OK backup ${BACKUP_FILE}"

echo "== 2/5 Actualizar deploy =="
cd "${DEPLOY}"
git fetch origin main
git checkout main
git pull --ff-only origin main
RELEASE="$(python3 -c "import json;print(json.load(open('release.json'))['release'])")"
SOURCE_SHA="$(python3 -c "import json;print(json.load(open('release.json'))['source_sha'])")"
echo "Release: ${RELEASE} source_sha=${SOURCE_SHA}"

echo "== 3/5 Desplegar imagen =="
export PYTHON_BIN="${PYTHON_BIN:-python3}"
"${DEPLOY}/scripts/validate_release.sh"
"${DEPLOY}/scripts/deploy.sh"

echo "== 4/5 Migraciones =="
"${DEPLOY}/scripts/operations.py" migrate --confirm-migrations

echo "== 5/5 Health + worker =="
docker exec "${API_CTR}" curl -sf http://127.0.0.1:8000/health
docker logs "${WORKER_CTR}" --tail 40 2>/dev/null || true
echo "OK P0 biometric sync release=${RELEASE}"
echo "Validar: sync force de un día con marcaciones; no debe aparecer biometric_sync_failed por ingest."