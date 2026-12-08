"""Manual photo sync: delegated Correspondencia session, durable progress in biometric_syncs."""
import logging
import time
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.biometric.api_client.errors import BiometricApiError
from app.biometric.models import Sync
from app.biometric.service import BiometricService
from app.core.config import get_settings
from app.core.errors import problem
from app.core.security import correspondencia_client_for_bearer
from app.db.session import get_engine, session_factory
from app.external.correspondencia.errors import CorrespondenciaError

logger = logging.getLogger(__name__)

PHOTO_SYNC_MARKER = '__photo_sync__'
SESSION_EXPIRED = 'photo_sync_session_expired'
PHOTO_RETRY_DELAY_SECONDS = 1.0
PHOTO_RETRY_ATTEMPTS = 3
TRANSIENT_BIOMETRIC_CODES = frozenset({
    'biometric_device_unreachable',
    'biometric_api_timeout',
    'biometric_api_unreachable',
    'biometric_api_error',
})
STOP_SYNC_BIOMETRIC_CODES = frozenset({'biometric_api_unauthorized'})


def _photo_plan(job: Sync) -> dict:
    if not job.planned_ranges or not isinstance(job.planned_ranges[0], dict):
        return {'photo_sync': {'saved': 0, 'no_biometric_photo': 0, 'skipped_existing': 0, 'errors': 0}}
    plan = dict(job.planned_ranges[0])
    stats = dict(plan.get('photo_sync') or {})
    for key in ('saved', 'no_biometric_photo', 'skipped_existing', 'errors'):
        stats.setdefault(key, 0)
    plan['photo_sync'] = stats
    return plan


def _persist_plan(db, job: Sync, plan: dict) -> None:
    job.planned_ranges = [plan]
    job.records_inserted = plan['photo_sync']['saved']
    job.records_duplicated = plan['photo_sync']['skipped_existing']
    job.error_records = plan['photo_sync']['errors']


def photo_stats_from_job(job: Sync) -> dict:
    return dict(_photo_plan(job).get('photo_sync') or {})


def recover_orphan_photo_jobs(factory=session_factory) -> None:
    """Jobs left queued/running after API restart cannot continue without the in-memory JWT."""
    with factory() as db:
        rows = db.scalars(
            select(Sync).where(
                Sync.source_file_name == PHOTO_SYNC_MARKER,
                Sync.status.in_(['queued', 'running']),
            )
        )
        now = datetime.now(timezone.utc)
        for job in rows:
            job.status = 'failed'
            job.error_code = 'photo_sync_interrupted'
            job.error_message = (
                'La sincronización de fotografías se interrumpió. Vuelva a iniciarla; '
                'las fotografías ya guardadas no se volverán a descargar.'
            )
            job.finished_at = now
        db.commit()


def enqueue_photo_sync(db, device_id, actor_id, employee_id=None):
    from app.biometric.storage import ensure_device

    ensure_device(db, device_id)
    plan = {'photo_sync': {'saved': 0, 'no_biometric_photo': 0, 'skipped_existing': 0, 'errors': 0}}
    if employee_id is not None:
        plan['employee_id'] = str(employee_id)
    job = Sync(
        device_id=device_id,
        origin='SOURCE_FILE',
        source_file_name=PHOTO_SYNC_MARKER,
        status='queued',
        executed_by_user_id_external=actor_id,
        planned_ranges=[plan],
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(getattr(exc.orig, 'diag', None), 'constraint_name', None) != 'uq_sync_photo_active':
            raise
        raise problem(
            'biometric_photo_sync_in_progress',
            'Ya existe una sincronización de fotografías activa.',
            409,
        ) from None
    return job


def _employee_has_photo(client, employee_id: uuid.UUID) -> bool:
    try:
        client.get_employee_photo(employee_id)
        return True
    except CorrespondenciaError as exc:
        if exc.code == 'employee_not_found':
            return False
        raise


def _session_expired(exc: Exception) -> bool:
    return isinstance(exc, CorrespondenciaError) and exc.status == 401


def _fetch_biometric_photo(service, engine, ci: str):
    last_error = None
    for attempt in range(PHOTO_RETRY_ATTEMPTS):
        try:
            with service.device_lock(engine):
                return service.photo(ci)
        except BiometricApiError as exc:
            last_error = exc
            if exc.code not in TRANSIENT_BIOMETRIC_CODES or attempt >= PHOTO_RETRY_ATTEMPTS - 1:
                raise
            time.sleep(PHOTO_RETRY_DELAY_SECONDS)
    if last_error is not None:
        raise last_error
    raise BiometricApiError('biometric_api_error', 'No se pudo leer la fotografia biometrica.')


def _record_photo_outcome(db_factory, job_id, *, no_photo=False, error=False, message=None) -> None:
    with db_factory() as db:
        job = db.get(Sync, job_id)
        plan = _photo_plan(job)
        stats = plan['photo_sync']
        if no_photo:
            stats['no_biometric_photo'] += 1
        elif error:
            stats['errors'] += 1
            if message:
                job.error_message = message
        _persist_plan(db, job, plan)
        db.commit()


def _summary_message(plan: dict) -> str:
    stats = plan['photo_sync']
    return (
        f"Guardadas: {stats['saved']}. "
        f"Sin foto en biométrico: {stats['no_biometric_photo']}. "
        f"Ya existían (omitidas): {stats['skipped_existing']}. "
        f"Errores: {stats['errors']}."
    )


def execute_photo_sync(job_id: uuid.UUID, bearer: str, *, factory=session_factory, bind=None,
                       service_factory=BiometricService) -> None:
    """Run one photo job using only the caller's delegated JWT (never persisted)."""
    settings = get_settings()
    client = correspondencia_client_for_bearer(bearer)
    try:
        client.get_authenticated_user(bearer)
    except CorrespondenciaError as exc:
        with factory() as db:
            job = db.get(Sync, job_id)
            if job is None:
                return
            job.status = 'failed'
            job.error_code = SESSION_EXPIRED if exc.status == 401 else exc.code
            job.error_message = 'La sesión no es válida para sincronizar fotografías.'
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
        return

    with factory() as db:
        job = db.scalar(
            select(Sync)
            .where(Sync.id == job_id, Sync.source_file_name == PHOTO_SYNC_MARKER)
            .with_for_update()
        )
        if job is None or job.status not in {'queued', 'running'}:
            return
        if job.status == 'running':
            job.status = 'failed'
            job.error_code = 'photo_sync_interrupted'
            job.error_message = 'La sincronización de fotografías quedó interrumpida.'
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
            return
        job.status = 'running'
        job.started_at = datetime.now(timezone.utc)
        db.commit()

    plan = {}
    try:
        with factory() as db:
            job = db.get(Sync, job_id)
            plan = _photo_plan(job)
            requested = plan.get('employee_id')

        if requested:
            employee = client.get_employee(requested)
            employees = [employee] if employee.is_active else []
        else:
            employees = []
            page = 1
            while True:
                rows, current, pages = client.list_employees(page=page, page_size=100, is_active=True)
                if current != page:
                    raise ValueError('Correspondencia pagination is inconsistent')
                employees.extend(rows)
                if page >= pages:
                    break
                page += 1
                if page > 1000:
                    raise ValueError('Correspondencia pagination limit exceeded')

        with factory() as db:
            job = db.get(Sync, job_id)
            plan = _photo_plan(job)
            job.records_received = len(employees)
            _persist_plan(db, job, plan)
            db.commit()

        service = service_factory()
        engine = bind if bind is not None else get_engine()

        for employee in employees:
            with factory() as db:
                job = db.get(Sync, job_id)
                if job.status != 'running':
                    return
                plan = _photo_plan(job)
                stats = plan['photo_sync']
                from app.core.identifiers import normalize_institutional_identifier

                ci = normalize_institutional_identifier(employee.document_number)
                if not ci:
                    stats['errors'] += 1
                    job.error_message = 'Se omitieron funcionarios sin CI vigente.'
                    _persist_plan(db, job, plan)
                    db.commit()
                    continue

            try:
                if _employee_has_photo(client, employee.id):
                    with factory() as db:
                        job = db.get(Sync, job_id)
                        plan = _photo_plan(job)
                        plan['photo_sync']['skipped_existing'] += 1
                        _persist_plan(db, job, plan)
                        db.commit()
                    continue

                image, mime_type = _fetch_biometric_photo(service, engine, ci)

                client.replace_employee_photo(employee.id, image, mime_type)
                with factory() as db:
                    job = db.get(Sync, job_id)
                    plan = _photo_plan(job)
                    plan['photo_sync']['saved'] += 1
                    _persist_plan(db, job, plan)
                    db.commit()
            except CorrespondenciaError as exc:
                if _session_expired(exc):
                    raise
                with factory() as db:
                    job = db.get(Sync, job_id)
                    plan = _photo_plan(job)
                    plan['photo_sync']['errors'] += 1
                    job.error_message = 'Algunas fotografías no se pudieron sincronizar.'
                    _persist_plan(db, job, plan)
                    db.commit()
            except BiometricApiError as exc:
                if exc.code in STOP_SYNC_BIOMETRIC_CODES:
                    raise
                if exc.code in {'biometric_photo_not_found', 'biometric_api_not_found'}:
                    logger.info(
                        'Photo sync no biometric photo job=%s employee=%s code=%s',
                        job_id, employee.id, exc.code,
                    )
                    _record_photo_outcome(factory, job_id, no_photo=True)
                    continue
                logger.warning(
                    'Photo sync biometric read failed job=%s employee=%s code=%s',
                    job_id, employee.id, exc.code,
                )
                _record_photo_outcome(
                    factory,
                    job_id,
                    error=True,
                    message='Algunas fotografías no se pudieron sincronizar.',
                )
                continue
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, dict) else {}
                if detail.get('code') == 'biometric_busy':
                    logger.warning('Photo sync device busy job=%s employee=%s', job_id, employee.id)
                    _record_photo_outcome(
                        factory,
                        job_id,
                        error=True,
                        message='Dispositivo ocupado; reintente la sincronización.',
                    )
                    continue
                raise
            except Exception:
                logger.warning('Photo sync employee failed job=%s employee=%s', job_id, employee.id, exc_info=True)
                with factory() as db:
                    job = db.get(Sync, job_id)
                    plan = _photo_plan(job)
                    plan['photo_sync']['errors'] += 1
                    job.error_message = 'Algunas fotografías no se pudieron sincronizar.'
                    _persist_plan(db, job, plan)
                    db.commit()

        with factory() as db:
            job = db.get(Sync, job_id)
            plan = _photo_plan(job)
            job.status = 'completed'
            job.error_message = _summary_message(plan)
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        code = detail.get('code', 'photo_sync_failed')
        with factory() as db:
            job = db.get(Sync, job_id)
            if job is None:
                return
            plan = _photo_plan(job)
            job.status = 'failed'
            job.error_code = code
            job.error_message = (
                f"{detail.get('message', 'Operación biométrica no disponible.')} {_summary_message(plan)}"
            ).strip()
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
    except CorrespondenciaError as exc:
        if _session_expired(exc):
            with factory() as db:
                job = db.get(Sync, job_id)
                if job is None:
                    return
                plan = _photo_plan(job)
                job.status = 'failed'
                job.error_code = SESSION_EXPIRED
                job.error_message = (
                    f"La sesión caducó. {_summary_message(plan)} "
                    'Renueve sesión y vuelva a iniciar la sincronización.'
                )
                job.finished_at = datetime.now(timezone.utc)
                db.commit()
            return
        raise
    except Exception as exc:
        logger.exception('Photo sync failed job=%s code=%s', job_id, getattr(exc, 'code', type(exc).__name__))
        with factory() as db:
            job = db.get(Sync, job_id)
            if job is None:
                return
            plan = _photo_plan(job)
            job.status = 'failed'
            job.error_code = getattr(exc, 'code', 'photo_sync_failed')
            suffix = _summary_message(plan) if plan.get('photo_sync') else ''
            job.error_message = (
                'No se completó la sincronización de fotografías. ' + suffix
            ).strip()
            job.finished_at = datetime.now(timezone.utc)
            db.commit()