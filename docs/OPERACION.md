# Operación de RRHH independiente

## Entrega y trazabilidad

SOURCE: https://github.com/AndyGuzmanEscalera/rrhh-sipe-sipe-api, develop.
SHA promovido: d21b8aa5ba3891c9b3b30277ce1fd6a11c3014fa.
DEPLOY: https://github.com/AndyGuzmanEscalera/rrh-sipesipe-deploy, main.
El repositorio propuesto inicialmente rrhh-sipe-sipe-api-deploy se creó vacío
antes del cambio de nombre solicitado; no recibe runtime ni push de esta entrega.
No se eliminó ni reutilizó ese repositorio.

Estructura: .env.example, .gitignore, .gitattributes, docker-compose.yml,
release.json, backend/{Dockerfile,.dockerignore,requirements.txt,app/,alembic/,
alembic.ini}, scripts/{prepare_deploy.py,operations.py,preflight.sh,deploy.sh,
validate_release.sh,healthcheck.sh,rollback.sh}, docs/OPERACION.md y tests operativos propios.

## Export-worker — volumen `rrhh_export_data`

El contenedor corre como usuario **rrhh (UID 1000)**. Si el volumen quedó con
propietario root (`755`), el worker falla al escribir ZIPs. Corrección **sin tocar
datos de negocio** (ejecutar en SERVITHOR con `.env` del proyecto):

```bash
export RELEASE_VERSION=$(python3 -c 'import json; print(json.load(open("release.json"))["release"])')
export SOURCE_SHA=$(python3 -c 'import json; print(json.load(open("release.json"))["source_sha"])')
docker compose --project-name rrhh-api-deploy --env-file .env -f docker-compose.yml \
  run --rm --no-deps --user root --entrypoint sh export-worker \
  -c 'mkdir -p /data/exports && chown -R 1000:1000 /data/exports && chmod 750 /data/exports'
```

Actualización de **solo aplicación** en SERVITHOR (esquema ya en `0012`, sin
`migrate --confirm-migrations`):

```bash
git fetch origin main && git merge --ff-only origin/main
bash scripts/preflight.sh
bash scripts/validate_release.sh
bash scripts/deploy.sh
bash scripts/healthcheck.sh
```

### Manifiesto `validated` local y `deploy`

`validate_release.sh` actualiza **solo** `release.json` a `status=validated`.
`deploy` admite ese único cambio en el checkout (porcelain ` M release.json` sin
`strip()`). **No** hacer commit de `release.json` desde SERVITHOR salvo política
explícita; el manifiesto validado puede permanecer solo en el servidor.

Tras validar en un release ya desplegado (p. ej. corrección de procedimiento sin
cambiar runtime), basta:

```bash
bash scripts/validate_release.sh
bash scripts/deploy.sh
```

## P0 — Migración bloqueada (`DATABASE_URL` / imagen antigua)

Causa raíz confirmada en deploy: al redefinir `environment` en `api` y
`export-worker`, YAML anulaba el bloque heredado de `x-runtime` y el contenedor
`api` (usado por `alembic upgrade`) quedaba **sin `DATABASE_URL`**. Los comandos
manuales `docker compose run ...` sin `RELEASE_VERSION`/`SOURCE_SHA` del manifiesto
muestran además la imagen `rrhh-sipe-sipe-api:local` con head Alembic antiguo
(p. ej. `0006_shift_management`); no usar esos resultados como referencia del
flujo `operations.py`.

Diagnóstico seguro en Debian (sin exponer secretos):

```bash
cd /ruta/rrh-sipesipe-deploy
git fetch origin main && git merge --ff-only origin/main
export RELEASE_VERSION=$(python3 -c 'import json; print(json.load(open("release.json"))["release"])')
export SOURCE_SHA=$(python3 -c 'import json; print(json.load(open("release.json"))["source_sha"])')
python3 -B scripts/operations.py preflight
docker compose --project-name rrhh-api-deploy --env-file .env -f docker-compose.yml config 2>/dev/null | grep -A3 'api:' | head
# Tras el fix, la sección api debe incluir DATABASE_URL y EXPORT_STORAGE_DIR.
```

Recuperación si la base sigue en `0011_photo_sync_active` (sin `stamp` ni edición
manual). El respaldo `.local/backups/` del intento fallido permanece válido.

```bash
python3 -B scripts/operations.py migrate --confirm-migrations
bash scripts/validate_release.sh
bash scripts/deploy.sh
bash scripts/healthcheck.sh
```

Si la migración no puede completarse y `alembic_version` sigue en `0011`, rollback
de aplicación hacia un release **validated** anterior compatible con `0011`
(revisar `git log release.json` en deploy), solo tras revisión explícita:

```bash
python3 -B scripts/operations.py rollback --schema-compatible --ref <SHA_DEPLOY_VALIDADO_0011>
```

## Release RRHH 1.0.27 — Días laborables (`qa-ce75c3595a29`)

SOURCE SHA: `ce75c3595a29c0b668251e821c87c85241358442`. Excluye sábados/domingos sin
`working_weekdays` ni calendario; requiere backfill SQL en turnos legacy antes del cierre.

```bash
psql ... -f backend/../scripts/sql/backfill_working_weekdays.sql
```

(El script vive en SOURCE `scripts/sql/`; copiar al servidor o ejecutar desde checkout API.)

Mantener commit deploy `4d0ac6d` (permisos Docker) al reconstruir imagen.

```bash
git switch main && git fetch origin main && git merge --ff-only origin/main
bash scripts/preflight.sh
bash scripts/validate_release.sh
bash scripts/deploy.sh
bash scripts/healthcheck.sh
```

Frontend **1.0.27+1** en Cloudflare Pages.

## Release RRHH 1.0.26 — Cierre asistencia (`qa-570f811f59f6`)

SOURCE SHA: `570f811f59f664eda1f0db1d8233daed21287d4a` (develop). Incluye detalle
diario sin ocultar jornadas laborables, hotfix papeletas (`2146297` en historial) y
documentación `ATTENDANCE_ORDERED_MARKS`. Alembic: `0013_export_format` si el
servidor aún no la tiene.

Antes de producción: ejecutar UAT en QA con `.env` `ATTENDANCE_ORDERED_MARKS=true`
(api + export-worker) tras comparar JSON legacy/ordered (`scripts/closure_algorithm_diff.py`
en SOURCE). No desplegar a producción sin firma RH.

**Permisos runtime:** si `prepare_deploy` corrió con umask restrictivo, archivos `600`
impedían arrancar servicios como `rrhh`. El `Dockerfile` aplica `chown`/`chmod a+rX`;
`prepare_deploy` normaliza `644`/`755` en `backend/`. Tras actualizar deploy, reconstruir
imagen (`deploy.sh`); no tocar permisos de `.env` ni volúmenes Postgres.

```bash
git switch main && git fetch origin main && git merge --ff-only origin/main
bash scripts/preflight.sh
bash scripts/validate_release.sh
bash scripts/deploy.sh
bash scripts/healthcheck.sh
```

Frontend 1.0.26+1: publicar `build/web` en Cloudflare Pages (SHA en repo RRHH `main`).

## Release RRHH 1.0.20 — Dashboard (`qa-d088a7db507c`)

SOURCE SHA: `d088a7db507c45709ebbbd749da210691219abee`. Head Alembic esperado:
`0012_rrhh_delivery_2_5` (si el servidor está en `0011_photo_sync_active`, migrar
antes de validar). El commit DEPLOY `58e8207` publicó el runtime con
`status=prepared`; `deploy` se detiene con *Release requires local validation* hasta
ejecutar la validación local oficial (sin alterar protecciones ni marcar
`validated` sin pruebas reales).

Orden en Debian (`.env` ya configurado, checkout actualizado en `main`):

```bash
git switch main
git fetch origin main
git merge --ff-only origin/main
bash scripts/preflight.sh
# Si alembic_version < 0012_rrhh_delivery_2_5 (p. ej. 0011):
python3 -B scripts/operations.py migrate --confirm-migrations
# Validación local obligatoria antes de deploy (actualiza release.json en el checkout):
bash scripts/validate_release.sh
python3 -B scripts/operations.py version    # debe mostrar "status": "validated"
bash scripts/deploy.sh
bash scripts/healthcheck.sh
python3 -B scripts/operations.py status
```

`validate` ejecuta `pytest tests/test_operations.py`, build, comprueba esquema en
head, levanta `api`, `worker`, `export-worker` y `postgres` healthy. No llama a
APIs externas. Tras validar, `release.json` local pasa a `validated`; `deploy`
admite únicamente ese cambio sin commit (árbol limpio en el resto). No editar el
manifiesto a mano. Para promociones futuras conviene `validate` en PC y push del
manifiesto `validated`.

## Actualización de Turnos

El manifiesto registra `qa-d21b8aa5ba38` como `validated`. Docker Compose
validó el runtime exacto en un proyecto desechable. PostgreSQL subió de
`0005_special_schedule_tolerances` a `0006_shift_management`. `alembic check`
confirmó el esquema. La API, el worker y PostgreSQL quedaron healthy, y
`GET /health` devolvió HTTP 200. OpenAPI incluyó los endpoints de Turnos y
vigencias. La suite de API ejecutó 284 pruebas en PostgreSQL aislado.

Desde el checkout existente en Debian, con el `.env` ya configurado:

```bash
git switch main
git fetch origin main
git merge --ff-only origin/main
bash scripts/preflight.sh
python3 -B scripts/operations.py migrate --confirm-migrations
bash scripts/deploy.sh
bash scripts/healthcheck.sh
python3 -B scripts/operations.py status
```

La migración crea el respaldo privado de la base existente antes de actualizarla.
La revisión 0006 añade tolerancias de entrada por jornada y tablas de auditoría.
Los valores históricos de tolerancia de salida se conservan en PostgreSQL.

## Entorno privado

La plantilla no contiene secretos reales. APP_ENV=production, DB propia rrhh_sipe,
POSTGRES_USER=rrhh y POSTGRES_PASSWORD privado (32 bytes hex o más).
Compose deriva DATABASE_URL hacia postgres:5432 dentro de su propia red.
No reutilizar passwords, volúmenes ni conexiones de Correspondencia/Gestión.

CORRESPONDENCIA_API_URL debe incluir el prefijo público real del maestro si existe;
TOKEN es opcional y no reemplaza la identidad del usuario; TIMEOUT=30.
No hay M2M dedicado acordado. No sustituirlo por una contraseña administrativa.
BIOMETRIC_API_URL=https://biometric.sipesipe.gob.bo, TOKEN vacío en plantilla,
TIMEOUT=60, DEVICE_ID=alcaldia-central. No hay pyzk ni conexión directa al reloj.
Tokens privados solo se cargan en el entorno autorizado, nunca se copian del PC.

Excepción QA actual: `APP_ENV=qa`, `ALLOW_PRIVATE_HTTP_CORRESPONDENCIA=true` y
`CORRESPONDENCIA_API_URL=http://backend:8000`. No se usan IPs Docker ni HTTPS público
para esa comunicación interna QA. Pydantic y preflight admiten exactamente ese
destino, sin credenciales/query/fragmento/path extra; no se admite HTTP público ni
HTTP en producción. El flag apagado es el default. API/worker se conectan a la red
externa existente correspondencia-deploy_edge además de sus redes RRHH; PostgreSQL
no se conecta allí. Preflight verifica que la red exista, sin crearla/modificarla.
En producción restaurar HTTPS estable y flag=false. El resto de CORS/cookies y
la URL biométrica permanecen sin cambios. Comandos: QA_CORRESPONDENCIA_INTERNA.md.

LOCAL_TIMEZONE=America/La_Paz; CORS_ALLOW_ORIGINS vacío para mismo origen, o lista
exacta de HTTPS autorizados. SESSION_COOKIE_SECURE=true, SameSite=lax, nombre
rrhh_refresh_token, ruta /auth cuando API se publica en raíz del dominio.
Si un proxy añade /api, ajustar cookie a /api/auth. No se cambia el router Flutter.
En producción, configurar SCHEDULER_ENABLED=true y SCHEDULER_INTERVAL_SECONDS=1800.
El worker descarga el día actual de America/La_Paz cada 30 minutos, incluso si ya
hay marcaciones guardadas. El scheduler puede quedar desactivado en QA.

RRHH_ENV_FILE admite un archivo privado externo en vez de .env. El proyecto Compose
predeterminado es rrhh-api-deploy. RRHH_COMPOSE_PROJECT permite únicamente nombres
de ese proyecto con sufijo para pruebas locales aisladas, sin adoptar volúmenes.
No pasar el contenido secreto en argumentos shell, tickets ni logs.

## Comandos siguientes en Debian — documentados, NO ejecutados

```bash
git clone --branch main https://github.com/AndyGuzmanEscalera/rrh-sipesipe-deploy.git
cd rrh-sipesipe-deploy
umask 077
cp .env.example .env
chmod 600 .env
${EDITOR:-nano} .env
# Completar URL y secretos privados; revisar puerto8300 y CORS/cookie.
bash scripts/preflight.sh
python3 -B scripts/operations.py migrate --confirm-migrations --initial-empty-db
bash scripts/deploy.sh
bash scripts/healthcheck.sh
python3 -B scripts/operations.py status
```

No se ejecutó SSH ni se creó ningún directorio en servidor. El operador elegirá
la ubicación de checkout; no se presupone /opt ni una ruta con datos existentes.
Preflight comprueba Docker Linux, Compose/config, archivo de entorno regular,
permisos600/400 en POSIX, campos/URLs/placeholders, release/runtime, checkout limpio
y puerto libre o propiedad de esta API. No consulta Correspondencia ni biométrico.

Migrate exige --confirm-migrations. --initial-empty-db comprueba que public no
tenga tablas; no sirve para adoptar una DB existente. En una actualización, omitir
ese flag: crea backup pg_dump privado en .local/backups antes de upgrade head.
Detiene API/worker y los deja detenidos si algo falla; deploy vuelve a levantarlos
solo después del chequeo de head. Migración aprobada inicial: 0001_rrhh.
No se ejecuta upgrade como efecto secundario de build/up/deploy.

Deploy exige release `validated` (véase `validate` / `validate_release.sh`) y árbol
limpio; build, PostgreSQL healthy, esquema correcto, up `api`/`worker`/`export-worker`
y healthcheck. No altera bases ajenas ni inicia túneles.
Health confirma `/health` 200, estados healthy de `api`, `worker`, `export-worker` y
`postgres`, y Alembic head. Las sondas de worker y export-worker comprueban proceso,
DB y revisión `0012_rrhh_delivery_2_5`. No prueba por sí sola acceso a servicios
externos.

## Rollback

Guardar el SHA DEPLOY aprobado antes de actualizar. Tras revisar compatibilidad:

```bash
bash scripts/rollback.sh --ref SHA_COMPLETO_DEPLOY_ANTERIOR --schema-compatible
```

La herramienta verifica checkout limpio y release anterior validated, hace checkout
detach del SHA aprobado, build y recrea API/worker. Nunca hace downgrade Alembic,
restore automático, down -v, prune ni elimina PostgreSQL. Si el esquema no es
compatible, detener y planificar recuperación/restore por separado. Conservar
backups fuera del repositorio y ensayar restauración antes de producción.
En un primer despliegue sin release previo, la recuperación es detener aplicación
y corregir configuración; no fingir que existe un rollback anterior.

## Cloudflare Tunnel propuesto — NO ejecutar ahora

Dominio futuro de esta API: https://rrhh.sipesipe.gob.bo.
Reutilizar el túnel municipal existente tras identificarlo y autorizar el cambio.
Insertar una entrada ANTES del catch-all, preservando todos los hostnames actuales:

```yaml
ingress:
  # Conservar entradas existentes...
  - hostname: rrhh.sipesipe.gob.bo
    service: http://127.0.0.1:8300
  - service: http_status:404
```

Si se usa túnel gestionado por archivo, comandos posteriores del operador:

```bash
cloudflared tunnel ingress validate
cloudflared tunnel route dns ID_TUNEL_EXISTENTE_APROBADO rrhh.sipesipe.gob.bo
# Recargar el servicio existente solo tras aprobar el config completo.
```

Si está gestionado desde dashboard, crear el Public Hostname equivalente allí y
no mezclar ambos métodos. No crear un túnel nuevo a ciegas ni abrir puertos del
router. No configurar noTLSVerify. TLS público termina en Cloudflare; origin es
HTTP solo loopback. No se ha verificado el túnel/config/puerto remoto porque no
se accedió al servidor. Este repo publica API; el hosting Flutter es una fase aparte.

## Validación local de esta entrega

Validación operativa y Compose en PC con configuración aleatoria exclusivamente
de prueba, upstreams .invalid.test y proyecto rrhh-api-deploy-validation-20261116.
Resultado definitivo de build, migración, health, worker, reinicio/persistencia y
tests registrado al cerrar la entrega. No usar esos valores como configuración QA.
Los artefactos locales quedan ignorados y el volumen de prueba es independiente.

## Riesgos pendientes para QA

Proveer secretos y URL maestra reales; verificar permisos efectivos MANAGER,
refresh/cookies/CORS en origen final y conectividad saliente HTTPS. Definir M2M si
se requiere. Aprobar reglas contractuales/calendarios/turnos/parámetros/políticas
pendientes; no cargar fixtures como reglas institucionales. Detener el sincronizador
anterior antes de habilitar uno nuevo: el lock solo coordina la misma DB RRHH.
Biometric API sigue leyendo histórico físico antes de filtrar/paginar; reportes
persistidos no dependen de ese servicio, pero sí del maestro para auth/cabecera.
Verificar puerto8300 real en Debian y túnel existente antes de tocar configuración.

## Validación release qa-64865f07f36d

Runtime preparado desde backend develop 64865f07f36d5ce108355b7560d9deb1e437127e; overlay QA preservado y aplicado. Validado en PC con Python 3.12.10: python -m unittest discover -s tests -q (20 pruebas OK, 1 omitida por plataforma). docker compose --env-file <archivo temporal> -f docker-compose.yml config --quiet pasó usando valores sintéticos, incluida POSTGRES_PASSWORD; el archivo temporal se eliminó. No se desplegó en Debian.

## Validación release qa-ff7a47586459

Runtime preparado desde backend develop ff7a47586459d37c60cb03310b83c1d202642cef; overlay QA conservado y aplicado. Validado en Windows con Python 3.12.10: `python -m unittest discover -s tests -q` (20 pruebas OK, 1 omitida por plataforma). `docker compose --env-file <archivo temporal> -f docker-compose.yml config --quiet` pasó con variables sintéticas, incluida `POSTGRES_PASSWORD`; el archivo temporal se eliminó. Backend focalizado: 51 pruebas OK. Flutter: `analyze` limpio, 102 pruebas OK y build web release OK. No se desplegó en Debian ni Cloudflare Pages.
## Actualización de aislamiento de sesiones

La actualización conserva la revisión Alembic vigente. Primero actualice el
deployment de Correspondencia y luego el de RRHH. Publique los builds web que
se sirven por separado después de que ambas API pasen sus healthchecks.

Las sesiones web nuevas usan una cookie HttpOnly con una ruta por pestaña.
La primera apertura con el nuevo build pide iniciar sesión. Los clientes con
el protocolo anterior mantienen sus rutas de autenticación durante el cambio.

## Validación release qa-9d14ae5c7285

Runtime preparado desde backend develop `9d14ae5c7285757d15eb078cbee380af4f3aedd6` (evaluación con turno vigente hoy en todo el rango). Sin migración nueva; head `0010_exit_auth_papeleta`. Prueba focalizada `tests/test_current_shift_report.py`. Frontend 1.0.11 alineado. No se desplegó en producción.
