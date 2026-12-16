# P0 deduplicación — release `qa-bfab6e3df957`

API SOURCE SHA: `bfab6e3df9578498be9d39f62e37b37a520338c8` (rama `develop`).

Mantener en `.env`: `ATTENDANCE_ORDERED_MARKS=true`.

Durante saneamiento: `BIOMETRIC_INGEST_FROZEN=true` en api y worker; reiniciar ambos.

Procedimiento completo por etapas: ver en el repositorio API  
`docs/P0_ATTENDANCE_DEDUPLICATION.md`.

Orden crítico: **backup → auditoría → dry-run → freeze → apply → audit --check-migration-ready → alembic 0014 → deploy → unfreeze**.

Auditoría sin desplegar: checkout API con estos scripts + `DATABASE_URL` de solo lectura.