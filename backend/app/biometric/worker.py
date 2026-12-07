"""Durable consumer. Scheduler is opt-in; no device calls when the queue is empty."""
import argparse
import logging
import time
from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from app.core.clock import local_today, local_timezone
from app.core.config import get_settings
from app.db.session import session_factory, get_engine
from app.biometric.models import Sync
from app.biometric.service import BiometricService
from app.biometric.api_client.errors import BiometricApiError
from app.biometric.storage import ensure_device, insert_raw, validate_rows
from app.biometric.coverage import coverage_map, begin_attempt, complete_attempt, fail_attempt
from app.biometric.sync_planner import SyncPlanner
from app.external.correspondencia.client import CorrespondenciaClient
from app.external.correspondencia.config import CorrespondenciaConfig

logger=logging.getLogger(__name__)
PHOTO_SYNC_MARKER='__photo_sync__'


def enqueue(db, device_id, start, end, actor_id=None, force=False):
    SyncPlanner().plan(start,end,{},local_today(),force=force)
    ensure_device(db,device_id)
    job = Sync(device_id=device_id, origin='SOURCE_API', requested_from=start, requested_to=end,
        executed_by_user_id_external=actor_id, force=force)
    db.add(job)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(getattr(exc.orig,'diag',None),'constraint_name',None) != 'uq_sync_active':
            raise
        from app.core.errors import problem
        raise problem('biometric_sync_in_progress','Ya existe una sincronización activa.',409) from None
    return job


def enqueue_photo_sync(db, device_id, actor_id, employee_id=None):
    """Create a durable photo job; it never reads or modifies RAW records."""
    ensure_device(db,device_id)
    active=db.scalar(select(Sync.id).where(Sync.device_id==device_id,
        Sync.source_file_name==PHOTO_SYNC_MARKER,Sync.status.in_(['queued','running'])).limit(1))
    if active is not None:
        from app.core.errors import problem
        raise problem('biometric_photo_sync_in_progress','Ya existe una sincronización de fotografías activa.',409)
    job=Sync(device_id=device_id,origin='SOURCE_FILE',source_file_name=PHOTO_SYNC_MARKER,
        status='queued',executed_by_user_id_external=actor_id,
        planned_ranges=[{'employee_id':str(employee_id)}] if employee_id else [])
    db.add(job)
    db.commit()
    return job


def _correspondencia_client():
    settings=get_settings()
    return CorrespondenciaClient(CorrespondenciaConfig(settings.correspondencia_api_url,
        settings.correspondencia_api_token.get_secret_value(),settings.correspondencia_api_timeout))


def run_photo_once(factory=session_factory, bind=None, service_factory=BiometricService,
                   client_factory=_correspondencia_client):
    """Process photos sequentially, preserving the worker's existing progress model."""
    with factory() as db:
        job=db.scalar(select(Sync).where(Sync.source_file_name==PHOTO_SYNC_MARKER,
            Sync.status.in_(['queued','running'])).order_by(Sync.created_at).with_for_update())
        if job is None:
            return False
        if job.status=='running':
            job.status,job.error_code,job.error_message='failed','photo_sync_interrupted','Worker anterior interrumpido.'
            job.finished_at=datetime.now(timezone.utc); db.commit(); return True
        job.status,job.started_at='running',datetime.now(timezone.utc); job_id=job.id; db.commit()
    try:
        client=client_factory()
        with factory() as db:
            job=db.get(Sync,job_id)
            requested=job.planned_ranges[0].get('employee_id') if job.planned_ranges else None
        if requested:
            employee=client.get_employee(requested)
            employees=[employee] if employee.is_active else []
        else:
            employees=[]; page=1
            while True:
                rows,current,pages=client.list_employees(page=page,page_size=100,is_active=True)
                if current != page: raise ValueError('Correspondencia pagination is inconsistent')
                employees.extend(rows)
                if page >= pages: break
                page += 1
                if page > 1000: raise ValueError('Correspondencia pagination limit exceeded')
        with factory() as db:
            job=db.get(Sync,job_id); job.records_received=len(employees); db.commit()
        service=service_factory()
        with service.device_lock(bind if bind is not None else get_engine()):
            for employee in employees:
                with factory() as db:
                    job=db.get(Sync,job_id); ci=(employee.document_number or '').strip()
                    if not ci:
                        job.error_records += 1
                        job.error_message='Se omitieron funcionarios sin CI vigente.'
                    else:
                        try:
                            image,mime_type=service.photo(ci)
                            client.replace_employee_photo(employee.id,image,mime_type)
                            job.records_inserted += 1
                        except Exception as exc:
                            logger.warning('Photo sync employee failed job=%s employee=%s code=%s',job_id,employee.id,
                                           getattr(exc,'code',type(exc).__name__))
                            # A gateway/auth/timeout failure is shared by every
                            # employee. Stop instead of issuing hundreds of
                            # identical requests to the unavailable device.
                            if isinstance(exc,BiometricApiError) and exc.code in {
                                'biometric_device_unreachable','biometric_api_timeout',
                                'biometric_api_unauthorized','biometric_api_error'}:
                                raise
                            job.error_records += 1
                            job.error_message='Algunas fotografías no se pudieron sincronizar; revise el conteo de errores.'
                    db.commit()
        with factory() as db:
            job=db.get(Sync,job_id); job.status='completed'; job.finished_at=datetime.now(timezone.utc); db.commit()
    except Exception as exc:
        logger.exception('Photo sync failed job=%s code=%s',job_id,getattr(exc,'code',type(exc).__name__))
        with factory() as db:
            job=db.get(Sync,job_id); job.status='failed'; job.error_code=getattr(exc,'code','photo_sync_failed')
            job.error_message='No se completó la sincronización de fotografías; revise los logs del servidor.'
            job.finished_at=datetime.now(timezone.utc); db.commit()
    return True


def run_once(factory=session_factory, bind=None, service_factory=BiometricService, today_fn=local_today):
    device_id = get_settings().biometric_device_id
    with factory() as db:
        if db.scalar(select(Sync.id).where(Sync.device_id==device_id, Sync.origin=='SOURCE_API',
                                          Sync.status.in_(['queued','running'])).limit(1)) is None:
            return False
    service = service_factory()
    with service.device_lock(bind if bind is not None else get_engine()):
        with factory() as db:
            job = db.scalar(select(Sync).where(Sync.device_id==service.config.device_id,
                Sync.origin=='SOURCE_API', Sync.status.in_(['queued','running']))
                .order_by(Sync.created_at,Sync.id).with_for_update())
            if job is None:
                return False
            job_id = job.id
            if job.status == 'running':
                fail_attempt(db,job.id,'biometric_interrupted')
                job.status,job.error_code,job.error_message='failed','biometric_interrupted','Worker anterior interrumpido.'
                job.finished_at=datetime.now(timezone.utc)
                db.commit()
                return True
            today = today_fn()
            intervals = SyncPlanner().plan(job.requested_from,job.requested_to,
                coverage_map(db,job.device_id,job.requested_from,job.requested_to),today,force=job.force)
            job.status,job.started_at='running',datetime.now(timezone.utc)
            job.planned_ranges=[{'start':r.start.isoformat(),'end':r.end.isoformat()} for r in intervals]
            db.commit()
        try:
            had_row_errors = False
            for interval in intervals:
                with factory() as db:
                    begin_attempt(db,db.get(Sync,job_id),interval)
                    db.commit()
                rows=service.download(interval.start,interval.end)
                valid, invalid = validate_rows(rows, device_id)
                outside = sum(not interval.start <= record.timestamp.date() <= interval.end
                              for record, _ in valid)
                with factory() as db:
                    received_job=db.get(Sync,job_id)
                    received_job.records_received+=len(rows)
                    received_job.error_records += invalid + outside
                    db.commit()
                if outside:
                    raise ValueError('Remote record outside requested range')
                with factory() as db:
                    job=db.get(Sync,job_id)
                    added = insert_raw(db, job.device_id, valid, job.origin, batch_id=job.id)
                    job.records_inserted+=added
                    job.records_duplicated += len(valid) - added
                    if invalid:
                        had_row_errors = True
                        fail_attempt(db, job.id, 'biometric_invalid_rows', interval=interval)
                    else:
                        complete_attempt(db,job,interval,today)
                    db.commit()
            with factory() as db:
                job=db.get(Sync,job_id)
                job.status = 'failed' if had_row_errors else 'completed'
                if had_row_errors:
                    job.error_code = 'biometric_invalid_rows'
                    job.error_message = 'Se guardaron las marcaciones válidas. Revise los errores y la cobertura del rango.'
                job.finished_at = datetime.now(timezone.utc)
                db.commit()
        except Exception as exc:
            code=exc.code if isinstance(exc,BiometricApiError) else 'biometric_sync_failed'
            logger.error('Biometric attendance sync failed: job=%s device=%s code=%s', job_id, device_id, code)
            with factory() as db:
                fail_attempt(db,job_id,code)
                job=db.get(Sync,job_id)
                job.status,job.error_code,job.error_message='failed',code,'No se completó el rango; revise cobertura por día.'
                job.finished_at=datetime.now(timezone.utc)
                db.commit()
        return True


def schedule_due(db, now=None):
    settings=get_settings()
    if not settings.scheduler_enabled:
        return None
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(local_timezone()).date()
    device_id = settings.biometric_device_id
    db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))'),
               {'scope': f'biometric-scheduler:{device_id}'})
    source = (Sync.device_id == device_id, Sync.origin == 'SOURCE_API')
    if db.scalar(select(Sync.id).where(*source, Sync.status.in_(['queued', 'running'])).limit(1)):
        return None
    last = db.scalar(select(Sync.created_at).where(
        *source, Sync.force.is_(True), Sync.executed_by_user_id_external.is_(None),
        Sync.requested_from == Sync.requested_to,
    ).order_by(Sync.created_at.desc()).limit(1))
    if last and (now - last).total_seconds() < settings.scheduler_interval_seconds:
        return None
    try:
        return enqueue(db, device_id, today, today, force=True)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        # Manual requests and other workers share the database's active-job guard.
        return None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once',action='store_true')
    args=parser.parse_args()
    while True:
        try:
            with session_factory() as db:
                schedule_due(db)
            run_once() or run_photo_once()
        except Exception:
            print('RRHH worker: operación no completada; revise configuración/cola.',flush=True)
            if args.once:
                raise SystemExit(1)
        if args.once:
            return
        time.sleep(get_settings().worker_poll_seconds)


if __name__=='__main__':
    main()
