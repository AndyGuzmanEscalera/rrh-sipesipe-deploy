"""Cola de exportación masiva de informes de asistencia."""
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.attendance.models import BulkExportJob
from app.core.config import get_settings
from app.core.errors import problem
from app.external.correspondencia.client import CorrespondenciaClient
from app.external.correspondencia.errors import CorrespondenciaError
from app.shifts.employee_directory import active_shift_snapshot

MAX_RANGE_DAYS = 367
INSTITUTION_NAME = 'Gobierno Autónomo Municipal de Sipe Sipe'


class ExportEmployeeInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    employee_id: uuid.UUID
    contract_type_id: uuid.UUID | None = None


class BulkExportInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    date_from: date
    date_to: date
    contract_filters: list[str] = Field(default_factory=list, max_length=50)
    employees: list[ExportEmployeeInput] = Field(default_factory=list, max_length=5000)
    output_format: Literal['pdf', 'zip'] = 'zip'


def _storage_root() -> Path:
    settings = get_settings()
    root = Path(settings.export_storage_dir or 'data/exports')
    root.mkdir(parents=True, exist_ok=True)
    probe = root / '.write_probe'
    try:
        probe.write_text('ok')
        probe.unlink(missing_ok=True)
    except OSError as exc:
        from app.core.errors import problem
        raise problem(
            'export_storage_not_writable',
            'El directorio de exportación no es escribible por el worker. '
            'Revise permisos del volumen export (usuario rrhh, UID 1000).',
            503,
        ) from exc
    return root


def _validate_range(date_from: date, date_to: date):
    if date_from > date_to or (date_to - date_from).days > MAX_RANGE_DAYS:
        raise problem('invalid_export_range', 'Seleccione un rango de hasta 367 días.', 422)


def _build_employee_plan(client: CorrespondenciaClient, db, payload: BulkExportInput) -> list[dict]:
    snapshot = active_shift_snapshot(db)
    allowed_contracts = {value.casefold() for value in payload.contract_filters if value}
    plan = []
    if payload.employees:
        for item in payload.employees:
            employee = client.get_employee(item.employee_id)
            if allowed_contracts and (employee.contract_type or '').casefold() not in allowed_contracts:
                raise problem('export_contract_mismatch',
                              'El funcionario no coincide con los filtros de contrato.', 422)
            assigned = snapshot.get(str(employee.id), {})
            plan.append({
                'employee_id': str(employee.id),
                'full_name': f'{employee.first_name} {employee.last_name}'.strip(),
                'document_number': employee.document_number,
                'unit_name': employee.unit_name,
                'position_name': employee.position_name,
                'contract_type': employee.contract_type,
                'contract_type_id': str(item.contract_type_id) if item.contract_type_id else None,
                'shift_id': assigned.get('shift_id'),
                'shift_name': assigned.get('shift_name'),
            })
        return plan

    page = 1
    total_pages = 1
    while page <= total_pages:
        rows, current, pages = client.list_employees(page=page, page_size=100, is_active=True)
        total_pages = max(pages, total_pages)
        if current != page:
            raise CorrespondenciaError('correspondencia_pagination_invalid')
        for employee in rows:
            if allowed_contracts and (employee.contract_type or '').casefold() not in allowed_contracts:
                continue
            assigned = snapshot.get(str(employee.id), {})
            plan.append({
                'employee_id': str(employee.id),
                'full_name': f'{employee.first_name} {employee.last_name}'.strip(),
                'document_number': employee.document_number,
                'unit_name': employee.unit_name,
                'position_name': employee.position_name,
                'contract_type': employee.contract_type,
                'contract_type_id': None,
                'shift_id': assigned.get('shift_id'),
                'shift_name': assigned.get('shift_name'),
            })
        page += 1
    if not plan:
        raise problem('export_empty_plan', 'No hay funcionarios para exportar.', 422)
    return plan


def enqueue_export(db, client, payload: BulkExportInput, actor_id: uuid.UUID) -> dict:
    _validate_range(payload.date_from, payload.date_to)
    plan = _build_employee_plan(client, db, payload)
    settings = get_settings()
    retention = timedelta(hours=settings.export_retention_hours or 48)
    job = BulkExportJob(
        date_from=payload.date_from,
        date_to=payload.date_to,
        contract_filters=list(payload.contract_filters),
        employee_plan=plan,
        output_format=payload.output_format,
        total_employees=len(plan),
        created_by_user_id_external=actor_id,
        expires_at=datetime.now(timezone.utc) + retention,
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(getattr(exc.orig, 'diag', None), 'constraint_name', None) == 'uq_bulk_export_active_user':
            raise problem('export_job_in_progress',
                          'Ya existe una exportación activa para este usuario.', 409) from None
        raise
    db.refresh(job)
    return job_output(job)


def preview_export(db, client, payload: BulkExportInput) -> dict:
    _validate_range(payload.date_from, payload.date_to)
    plan = _build_employee_plan(client, db, payload)
    contracts: dict[str, int] = {}
    for row in plan:
        key = row.get('contract_type') or 'sin_contrato'
        contracts[key] = contracts.get(key, 0) + 1
    return {
        'date_from': payload.date_from.isoformat(),
        'date_to': payload.date_to.isoformat(),
        'total_employees': len(plan),
        'contracts': [{'contract_type': key, 'count': value}
                      for key, value in sorted(contracts.items())],
        'employees_preview': plan[:25],
    }


def list_export_jobs(db, actor_id: uuid.UUID, *, limit: int, offset: int) -> list[dict]:
    rows = db.scalars(select(BulkExportJob).where(
        BulkExportJob.created_by_user_id_external == actor_id
    ).order_by(BulkExportJob.created_at.desc(), BulkExportJob.id.desc()).offset(offset).limit(limit))
    return [job_output(job) for job in rows]


def get_export_job(db, job_id: uuid.UUID, actor_id: uuid.UUID | None = None):
    job = db.get(BulkExportJob, job_id)
    if job is None:
        raise problem('export_job_not_found', 'La exportación no existe.', 404)
    if actor_id is not None and job.created_by_user_id_external != actor_id:
        raise problem('export_job_forbidden', 'No puede consultar esta exportación.', 403)
    return job_output(job)


def job_output(job: BulkExportJob) -> dict:
    return {
        'id': str(job.id),
        'output_format': job.output_format or 'zip',
        'filename': export_filename(job),
        'status': ('expired' if job.status == 'completed' and job.expires_at
                   and job.expires_at <= datetime.now(timezone.utc) else job.status),
        'date_from': job.date_from.isoformat(),
        'date_to': job.date_to.isoformat(),
        'contract_filters': list(job.contract_filters or []),
        'total_employees': job.total_employees,
        'processed_count': job.processed_count,
        'generated_count': job.generated_count,
        'skipped_count': job.skipped_count,
        'error_count': job.error_count,
        'incidents': list(job.incidents or []),
        'zip_path': job.zip_path,
        'error_message': job.error_message,
        'created_at': job.created_at.isoformat() if job.created_at else None,
        'started_at': job.started_at.isoformat() if job.started_at else None,
        'finished_at': job.finished_at.isoformat() if job.finished_at else None,
        'expires_at': job.expires_at.isoformat() if job.expires_at else None,
    }


def export_filename(job: BulkExportJob) -> str:
    if job.output_format != 'pdf':
        return f'asistencia_{job.id}.zip'
    start, end = job.date_from, job.date_to
    if start.day == 1 and start.month == end.month and start.year == end.year:
        from calendar import monthrange
        if end.day == monthrange(end.year, end.month)[1]:
            months = ('Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
                      'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre')
            return f'Asistencia_{months[start.month - 1]}_{start.year}.pdf'
    return f'Asistencia_{start.isoformat()}_{end.isoformat()}.pdf'


def zip_file_for_job(db, job_id: uuid.UUID, actor_id: uuid.UUID) -> Path:
    job = db.get(BulkExportJob, job_id)
    if job is None:
        raise problem('export_job_not_found', 'La exportación no existe.', 404)
    if job.created_by_user_id_external != actor_id:
        raise problem('export_job_forbidden', 'No puede descargar esta exportación.', 403)
    if job.status != 'completed' or not job.zip_path:
        raise problem('export_job_not_ready', 'La exportación aún no está lista.', 409)
    path = Path(job.zip_path)
    if not path.is_file():
        raise problem('export_job_not_ready', 'El archivo ya no está disponible.', 410)
    if job.expires_at and job.expires_at < datetime.now(timezone.utc):
        raise problem('export_job_expired', 'La exportación expiró.', 410)
    return path
