# Release qa-eefe8896a3e3 — Respaldo horario habitual (urgente)

- **Source:** `eefe8896a3e319676cddc4f23cf503e3635c9548`
- **Alembic:** `0015_shift_role_unplanned` (sin migración)

## Cambio

Días del informe **anteriores** a `assignment.valid_from` usan el turno habitual permanente de respaldo y los bloques del turno aunque el alta técnica sea posterior.

## SERVITHOR

```bash
cd /opt/rrh-sipesipe-deploy
sudo cp -a release.json "release.json.bak-$(date +%Y%m%d%H%M)"
git pull
python3 scripts/operations.py validate
python3 scripts/operations.py update
```

Rollback: restaurar `release.json.bak` y commit deploy `007da2a` (qa-d1999a4) si fuera necesario.

## Prueba funcional mínima

Funcionario con turno dado de alta el 07/12; informe 01–31/12; día 04/12 con marcaciones → asistencia evaluada (no `employee_shift_source`).