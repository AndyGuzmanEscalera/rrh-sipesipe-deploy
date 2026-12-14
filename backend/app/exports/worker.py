"""Worker de exportación masiva (poll independiente)."""
import argparse
import logging
import re
import unicodedata
import time
from tempfile import TemporaryDirectory
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import session_factory, get_engine
from app.attendance.models import BulkExportJob
from app.exports.pdf_report import build_attendance_pdf
from app.exports.service import _storage_root
from app.exports.correspondencia import correspondencia_client_for_export_job
from app.reports.service import ReportService
from app.attendance.special_schedules import list_schedules, schedule_output
from app.shifts.management import shift_catalog

logger = logging.getLogger(__name__)
MAX_CONCURRENT = 2


def recover_interrupted_jobs(factory=session_factory):
    with factory() as db:
        rows = list(db.scalars(select(BulkExportJob).where(
            BulkExportJob.status == 'processing')))
        for job in rows:
            job.status = 'pending'
            job.started_at = None
            job.error_message = None
            job.processed_count = 0
            job.generated_count = 0
            job.skipped_count = 0
            job.error_count = 0
            job.incidents = []
        if rows:
            db.commit()


def _safe_folder(name: str | None) -> str:
    text = (name or '').strip()
    folder = ''.join(char if char.isalnum() or char in '._- ' else '_' for char in text)[:80]
    return folder.strip('. ') or 'sin_contrato'


def _employee_filename(full_name: str, employee_id: uuid.UUID, directory: Path) -> str:
    plain = unicodedata.normalize('NFKD', full_name.upper()).encode('ascii', 'ignore').decode()
    stem = re.sub(r'[^A-Z0-9]+', '_', plain).strip('_')[:150].rstrip('_') or 'FUNCIONARIO'
    if stem in {'CON', 'PRN', 'AUX', 'NUL'} or re.fullmatch(r'(?:COM|LPT)[1-9]', stem):
        stem = 'FUNCIONARIO_' + stem
    name = f'{stem}.pdf'
    if (directory / name).exists():
        name = f'{stem}_{employee_id.hex}.pdf'
        suffix = 2
        while (directory / name).exists():
            name = f'{stem}_{employee_id.hex}_{suffix}.pdf'
            suffix += 1
    return name


_NO_SHIFT = {
    'id': '', 'name': 'Sin turno asignado', 'schedule_effective_from': '1901-01-01',
    'blocks': [],
}


def _pdf_shift(report, assigned_id, shifts_by_name, shifts_by_id):
    for name in report.configured_shift_names:
        if name in shifts_by_name:
            return shifts_by_name[name]
    return shifts_by_id.get(assigned_id, _NO_SHIFT)


def process_job(db, job: BulkExportJob, client) -> None:
    storage = _storage_root()
    with TemporaryDirectory(prefix=f'{job.id}-', dir=storage) as workspace:
        _write_job(db, job, client, Path(workspace), storage)


def _write_job(db, job, client, root: Path, storage: Path):
    incidents = list(job.incidents or [])
    service = ReportService(db, client)
    shifts = shift_catalog(db, active=True)
    by_id = {str(shift['id']): shift for shift in shifts}
    by_name = {}
    for shift in shifts:
        by_name.setdefault(shift['name'], shift)
    schedules = [schedule_output(row, ids) for row, ids in
                 list_schedules(db, job.date_from, job.date_to, True)]
    consolidated = job.output_format == 'pdf'
    plan = job.employee_plan
    if consolidated:
        plan = sorted(plan, key=lambda row: ((row.get('contract_type') or '').casefold(),
                                             row['full_name'].casefold(), row['employee_id']))
    documents = []
    for entry in plan:
        job.processed_count += 1
        employee_id = uuid.UUID(entry['employee_id'])
        try:
            report = service.report_range(employee_id, job.date_from, job.date_to)
            if not report.days and not consolidated:
                job.skipped_count += 1
                continue
            shift = _pdf_shift(report, entry.get('shift_id'), by_name, by_id)
            pdf_bytes = build_attendance_pdf(report, shift, schedules)
            folder = _safe_folder(entry.get('contract_type'))
            target_dir = root / folder
            target_dir.mkdir(parents=True, exist_ok=True)
            file_name = _employee_filename(report.employee.full_name, employee_id, target_dir)
            path = target_dir / file_name
            path.write_bytes(pdf_bytes)
            documents.append(path)
            job.generated_count += 1
        except Exception as exc:
            logger.exception('Bulk export failed for employee=%s job=%s', employee_id, job.id)
            job.error_count += 1
            incidents.append({'employee_id': entry['employee_id'], 'error': str(exc)[:300]})
        finally:
            db.commit()
    if documents:
        extension = 'pdf' if consolidated else 'zip'
        destination = storage / f'{job.id}.{extension}'
        temporary = root / f'export.{extension}'
        if consolidated:
            import pikepdf
            with pikepdf.Pdf.new() as merged:
                for path in documents:
                    with pikepdf.Pdf.open(path) as source:
                        merged.pages.extend(source.pages)
                merged.save(temporary)
        else:
            with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for path in documents:
                    archive.write(path, arcname=str(path.relative_to(root)))
        temporary.replace(destination)
        job.zip_path = str(destination)
    job.incidents = incidents
    job.status = 'completed' if job.generated_count else 'failed'
    if job.status == 'failed' and not job.error_message:
        job.error_message = 'No se generó ningún PDF.'
    job.finished_at = datetime.now(timezone.utc)


def run_once(factory=session_factory) -> bool:
    with factory() as db:
        active = db.scalar(select(BulkExportJob.id).where(
            BulkExportJob.status == 'processing').limit(MAX_CONCURRENT))
        if active is not None:
            running = db.scalar(select(BulkExportJob.id).where(
                BulkExportJob.status == 'processing').offset(MAX_CONCURRENT - 1).limit(1))
            if running is not None:
                return False
        job = db.scalar(select(BulkExportJob).where(
            BulkExportJob.status == 'pending').order_by(
            BulkExportJob.created_at).with_for_update(skip_locked=True))
        if job is None:
            return False
        job.status = 'processing'
        job.started_at = datetime.now(timezone.utc)
        db.commit()
        job_id = job.id
    with factory() as db:
        job = db.get(BulkExportJob, job_id)
        client = correspondencia_client_for_export_job(list(job.employee_plan or []))
        try:
            process_job(db, job, client)
        except Exception:
            logger.exception('Bulk export job failed job=%s', job_id)
            job.status = 'failed'
            job.error_message = 'No se pudo generar el archivo de exportación.'
            job.finished_at = datetime.now(timezone.utc)
        db.commit()
    return True


def poll_loop(factory=session_factory, sleep_seconds: float | None = None):
    recover_interrupted_jobs(factory)
    _storage_root()  # falla temprano si EXPORT_STORAGE_DIR no es escribible
    delay = sleep_seconds or get_settings().worker_poll_seconds
    while True:
        if not run_once(factory):
            time.sleep(delay)


def main():
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description='RRHH bulk export worker')
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    recover_interrupted_jobs()
    if args.once:
        run_once()
    else:
        poll_loop()


if __name__ == '__main__':
    main()
