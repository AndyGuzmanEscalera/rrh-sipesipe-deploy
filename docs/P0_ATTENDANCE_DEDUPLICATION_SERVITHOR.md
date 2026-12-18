# P0 deduplicación lógica — SERVITHOR

Release: **`qa-42dd22070fe0`** — API `42dd22070fe01ac65e595df8c8f3cf57a34e7770` (`develop`).

**Enfoque:** conservar todo el RAW histórico; colapsar duplicados en **ingesta** y **lectura**.  
**No** ejecutar `deduplicate_attendance_marks --apply` (deshabilitado). **No** aplicar migración 0014 (retirada).

## Comando único (recomendado)

Desde el servidor, tras `git pull` del script en el repo deploy:

```bash
chmod +x /opt/rrh-sipesipe-deploy/scripts/deploy_logical_dedup_servithor.sh
/opt/rrh-sipesipe-deploy/scripts/deploy_logical_dedup_servithor.sh
```

Variables opcionales: `DEPLOY`, `BACKUP_ROOT`, `COMPOSE_PROJECT`.

## Qué hace el script

1. Respaldo `pg_dump -Fc` en `/var/backups/municipal/rrhh_updates`
2. `git pull` de `main` del repo deploy (runtime + `release.json`)
3. `validate_release.sh` + `deploy.sh`
4. `operations migrate --confirm-migrations` (head sin 0014)
5. Auditoría `--check-logical-only` (informa redundantes RAW; no bloquea)
6. Informe `deduplicate_attendance_marks` + healthcheck

## Rollback

Restaurar el dump del paso 1 y volver al release anterior (`qa-9b43a0203807` o el vigente antes del cambio) con `rollback.sh` / redeploy habitual.

## Datos de referencia (auditoría previa)

~140.598 RAW, ~13.811 redundantes, ~126.787 efectivas por CI+segundo — el cálculo de asistencia debe coincidir tras el despliegue sin borrar filas.

Mantener `ATTENDANCE_ORDERED_MARKS=true`.