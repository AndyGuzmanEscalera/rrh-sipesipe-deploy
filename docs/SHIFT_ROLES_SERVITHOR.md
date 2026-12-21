# SERVITHOR — Roles de turno (cierre producción)

Incluye migraciones **`0014_shift_role_campaigns`** y **`0015_shift_role_unplanned`**. Imagen API alineada al `source_sha` de `release.json`.

## Respaldo (antes de migrar)

```bash
cd "${DEPLOY:-/opt/rrh-sipesipe-deploy}"
export RELEASE_VERSION=$(python3 -c 'import json; print(json.load(open("release.json"))["release"])')
export SOURCE_SHA=$(python3 -c 'import json; print(json.load(open("release.json"))["source_sha"])')
docker exec "${COMPOSE_PROJECT:-rrhh-api-deploy}-postgres-1" \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f "/tmp/pre_shift_roles_${RELEASE_VERSION}.dump"
```

## Promoción local (equipo de desarrollo)

```powershell
cd C:\dev\rrhh_sipe_sipe_api_deploy
python scripts\prepare_deploy.py --source C:\dev\rrhh_sipe_sipe_api --expected-source-sha <SHA_40>
git add backend release.json
git commit -m "Release qa-<SHA12> shift roles cierre"
git push origin main
```

## Despliegue en SERVITHOR (no ejecutar sin ventana acordada)

```bash
cd /opt/rrh-sipesipe-deploy   # ajustar ruta real
git fetch origin main && git merge --ff-only origin/main
export RELEASE_VERSION=$(python3 -c 'import json; print(json.load(open("release.json"))["release"])')
export SOURCE_SHA=$(python3 -c 'import json; print(json.load(open("release.json"))["source_sha"])')
bash scripts/preflight.sh
# Si la base está en 0013, migrar antes de validar/desplegar:
python3 -B scripts/operations.py migrate --confirm-migrations
bash scripts/validate_release.sh --confirm-local-validation
bash scripts/deploy.sh
python3 -B scripts/operations.py migrate --confirm-migrations
bash scripts/healthcheck.sh
```

## Verificación funcional mínima

- `GET /rrhh/shift-roles` → 200
- `POST /rrhh/shift-roles/{id}/validate` en borrador → `valid: true` o errores detallados
- Informe asistencia: día sin planificación → `shift_role: null` y horario habitual
- Descanso explícito del rol → día no laborable del rol, sin fallback habitual

## Rollback de aplicación

Revertir `release.json` / tag deploy anterior validado y `bash scripts/deploy.sh`. Las tablas `shift_role_*` son aditivas; no es obligatorio borrarlas al revertir solo la imagen.

## Frontend Flutter

Desplegar build web estático ≥ commit `main` con editor completo (`ShiftRoleEditorPage`). Sin cambios de API adicionales respecto al backend promovido.