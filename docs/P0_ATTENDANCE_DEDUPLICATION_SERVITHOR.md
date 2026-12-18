# P0 deduplicación — procedimiento SERVITHOR

Release: **`qa-cbfad1e74db3`** — API `cbfad1e74db3e9ac5e6df18a21420a2007d1a0e0` (`develop`; fix agrupación `to_char`/`GROUP BY` en auditoría y saneamiento ampliado a todos los grupos duplicados).

**No ejecutar `validate_release.sh` ni `deploy.sh` antes de completar saneamiento y migración 0014.**  
`validate_release.sh` exige Alembic en `head` y **arranca api/worker/export-worker**; `operations migrate` también migra y debe ejecutarse **después** del saneamiento.

Ruta de respaldos municipal: **`/var/backups/municipal/rrhh_updates`**  
Contenedores productivos: `rrhh-api-deploy-postgres-1`, `rrhh-api-deploy-api-1`, `rrhh-api-deploy-worker-1`, `rrhh-api-deploy-export-worker-1`  
Directorio deploy: `/opt/rrh-sipesipe-deploy`  
Mantener: `ATTENDANCE_ORDERED_MARKS=true`. **No** usar `BIOMETRIC_INGEST_FROZEN` en el backend anterior (no existe): detener contenedores escritores.

Variables útiles (ajustar nombres de red/proyecto):

```bash
set -euo pipefail
export DEPLOY=/opt/rrh-sipesipe-deploy
export BACKUP_ROOT=/var/backups/municipal/rrhh_updates
export STAMP=$(date +%Y%m%d_%H%M%S)
export BACKUP_FILE="${BACKUP_ROOT}/rrhh_pre_dedup_${STAMP}.dump"
export COMPOSE_PROJECT=rrhh-api-deploy
export PG_CTR="${COMPOSE_PROJECT}-postgres-1"
export NET=$(docker inspect "${PG_CTR}" --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}' | head -1)
```

---

## Etapa 1 — Respaldo verificado

```bash
mkdir -p "${BACKUP_ROOT}"
docker exec "${PG_CTR}" sh -ec 'test -n "$POSTGRES_USER" && test -n "$POSTGRES_DB" && pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/pre_dedup.dump'
docker cp "${PG_CTR}:/tmp/pre_dedup.dump" "${BACKUP_FILE}"
test -s "${BACKUP_FILE}"
docker cp "${BACKUP_FILE}" "${PG_CTR}:/tmp/verify.dump"
docker exec "${PG_CTR}" pg_restore -l /tmp/verify.dump >/dev/null
echo "OK backup ${BACKUP_FILE}"
```

---

## Etapa 2 — Auditoría histórica (solo lectura, sin tocar productivo)

Imagen nueva **sin** reemplazar api/worker productivos: contenedor operativo temporal en la misma red PostgreSQL.

```bash
cd "${DEPLOY}"
export RELEASE_IMAGE=$(grep -E '^RELEASE_VERSION=' .env | cut -d= -f2- | tr -d '"')
# o imagen construida local: rrhh-api-deploy-api
docker run --rm --network "${NET}" \
  -e DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${COMPOSE_PROJECT}-postgres-1:5432/${POSTGRES_DB}" \
  -v "${BACKUP_ROOT}:${BACKUP_ROOT}" \
  "${RELEASE_IMAGE:-rrhh-api-deploy-api}" \
  python -B -m app.scripts.audit_attendance_duplicates \
    --format json -o "${BACKUP_ROOT}/dup_audit_${STAMP}.json"
test -s "${BACKUP_ROOT}/dup_audit_${STAMP}.json"
echo "OK auditoría"
```

**Auditoría sin desplegar:** usar checkout del API en un host con `DATABASE_URL` de solo lectura y el mismo módulo `app.scripts.audit_attendance_duplicates` (no modifica BD).

---

## Etapa 3 — DRY RUN saneamiento

Mismo contenedor operativo:

```bash
docker run --rm --network "${NET}" \
  -e DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${COMPOSE_PROJECT}-postgres-1:5432/${POSTGRES_DB}" \
  -v "${BACKUP_ROOT}:${BACKUP_ROOT}" \
  "${RELEASE_IMAGE:-rrhh-api-deploy-api}" \
  python -B -m app.scripts.deduplicate_attendance_marks \
    --manifest "${BACKUP_ROOT}/dedup_dry_run_${STAMP}.json"
test -s "${BACKUP_ROOT}/dedup_dry_run_${STAMP}.json"
echo "OK dry-run"
```

---

## Etapa 4 — Suspender **todas** las escrituras (PostgreSQL sigue activo)

Detener servicios productivos que escriben marcaciones o evalúan con writers; **no** parar postgres.

```bash
cd "${DEPLOY}"
docker compose stop api worker export-worker
docker ps --filter name="${COMPOSE_PROJECT}" --format '{{.Names}} {{.Status}}' | grep -v postgres
# No debe quedar api/worker/export-worker en ejecución
```

---

## Etapa 5 — Saneamiento definitivo (aprobación explícita)

```bash
docker run --rm --network "${NET}" \
  -e DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${COMPOSE_PROJECT}-postgres-1:5432/${POSTGRES_DB}" \
  -v "${BACKUP_ROOT}:${BACKUP_ROOT}" \
  "${RELEASE_IMAGE:-rrhh-api-deploy-api}" \
  python -B -m app.scripts.deduplicate_attendance_marks \
    --apply --confirm \
    --backup-check "${BACKUP_FILE}" \
    --manifest "${BACKUP_ROOT}/dedup_apply_${STAMP}.json"
test -s "${BACKUP_ROOT}/dedup_apply_${STAMP}.json"
echo "OK saneamiento"
```

---

## Etapa 6 — Validación post-saneamiento

```bash
docker run --rm --network "${NET}" \
  -e DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${COMPOSE_PROJECT}-postgres-1:5432/${POSTGRES_DB}" \
  -v "${BACKUP_ROOT}:${BACKUP_ROOT}" \
  "${RELEASE_IMAGE:-rrhh-api-deploy-api}" \
  python -B -m app.scripts.audit_attendance_duplicates --check-migration-ready
echo "OK listo para migración 0014"
```

---

## Etapa 7 — Migración Alembic 0014

Usar flujo oficial (**detiene writers**, respaldo adicional, `alembic upgrade head`). Ejecutar con writers ya detenidos:

```bash
cd "${DEPLOY}"
python3 -B scripts/operations.py migrate --confirm-migrations
```

Verificar:

```bash
docker compose run --rm --no-deps api python -m alembic current | grep 0014_biometric_logical_dedup
```

**No** ejecutar `validate_release.sh` antes de esta etapa si la BD no estaba en `head`.

---

## Etapa 8 — Despliegue backend P0

```bash
cd "${DEPLOY}"
bash scripts/preflight.sh
bash scripts/validate_release.sh   # solo ahora: exige HEAD + levanta servicios para validación local en host de deploy
bash scripts/deploy.sh
bash scripts/healthcheck.sh
```

En producción SERVITHOR, si la validación ya se hizo en QA, puede seguirse la política local: `operations validate` en staging y en prod solo `deploy` tras migración, según `release.json status=validated`.

---

## Etapa 9 — Reactivación (recrear contenedores si hubo cambios `.env`)

```bash
cd "${DEPLOY}"
docker compose up -d --force-recreate api worker export-worker
docker compose ps
```

---

## Etapa 10 — Verificación final

```bash
docker run --rm --network "${NET}" \
  -e DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${COMPOSE_PROJECT}-postgres-1:5432/${POSTGRES_DB}" \
  "${RELEASE_IMAGE:-rrhh-api-deploy-api}" \
  python -B -m app.scripts.audit_attendance_duplicates --check-migration-ready
curl -fsS http://127.0.0.1:8200/health
```

---

## Rollback (respaldo custom `-Fc`)

Con writers detenidos:

```bash
docker compose stop api worker export-worker
docker cp "${BACKUP_FILE}" "${PG_CTR}:/tmp/rollback.dump"
docker exec "${PG_CTR}" sh -ec 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --exit-on-error /tmp/rollback.dump'
```

Luego imagen/deploy anterior (`scripts/rollback.sh --ref <SHA_DEPLOY_ANTERIOR> --schema-compatible`) si la aplicación también retrocede.

Si 0014 llegó a aplicarse y el rollback es solo de datos, el esquema puede seguir en `head`; si se restaura dump **anterior** a 0014, los índices únicos parciales desaparecen con el restore completo del volumen lógico — **el dump manda**.

---

## Errores: detener procedimiento

Todas las etapas usan `set -euo pipefail` en scripts manuales. Cualquier `test`, `pg_restore -l`, `--check-migration-ready` (exit 1) o `migrate` fallido debe abortar antes de la fase siguiente.