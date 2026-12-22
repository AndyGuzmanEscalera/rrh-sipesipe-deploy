# Release qa-d1999a4d7b9d — Horarios habituales y roles de turno

- **Source API:** `d1999a4d7b9dbc1d7a6fd0e44278a8c185eaffbf` (`develop`)
- **Flutter:** `1.0.29+1` (`main`)
- **Alembic:** `0015_shift_role_unplanned` (sin migración nueva)

## Respaldo antes de actualizar (SERVITHOR)

```bash
cd /opt/rrh-sipesipe-deploy
sudo cp -a release.json "release.json.bak-$(date +%Y%m%d%H%M)"
sudo docker compose ps > "compose-ps.bak-$(date +%Y%m%d%H%M).txt"
# Backup lógico RRHH (ajustar credenciales según .env del host):
# sudo docker compose exec -T postgres pg_dump -U rrhh -Fc rrhh_sipe > "/var/backups/rrhh_sipe_$(date +%Y%m%d).dump"
```

## Rollback

1. Restaurar `release.json.bak-*` y el árbol `backend/` del tag/commit deploy anterior (`qa-c05ed33ddb6f`).
2. `sudo docker compose pull` (imagen anterior) o etiqueta local guardada.
3. `python3 scripts/operations.py update` con el release anterior (sin migraciones hacia atrás en 0015).
4. Verificar healthchecks y un informe de asistencia de prueba.

## Actualización (ejecutar manualmente)

```bash
cd /opt/rrh-sipesipe-deploy
git fetch origin
git checkout main   # o rama deploy institucional
git pull
# Confirmar release.json → qa-d1999a4d7b9d y source_sha d1999a4...
python3 scripts/operations.py validate
python3 scripts/operations.py update
```

No ejecutar `docker volume rm`. Detener solo si `validate`/`update` lo exige y el puerto 8300 esté libre.

## Pruebas funcionales en producción (controladas)

- Funcionario administrativo sin rol: informe diciembre habitual.
- Rol 07–11 solo con celdas asignadas; día 09 Sara (2 marcaciones si aplica).
- Asignación turno con vigencia 01/12 y confirmación histórica.
- Regenerar/consultar asistencia tras publicar rol (sin suite pytest en PG prod).

## Omitidas (no aprobadas)

- `pytest` integración PostgreSQL local (Docker no disponible en build).