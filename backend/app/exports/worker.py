"""Worker de exportación masiva (poll independiente)."""
import argparse
import logging
import time
from tempfile import TemporaryDirectory
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.shifts.models import Segment
from app.db.session import session_factory, get_engine
from app.attendance.models import BulkExportJob
from app.exports.pdf_report import build_attendance_pdf
from app.exports.service import _storage_root
from app.exports.correspondencia import correspondencia_client_for_export_job
from app.reports.service import ReportService
from app.shifts.management import get_shift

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


def _safe_folder(name: str) -> str:
    text = (name or 'sin_contrato').strip()
    return ''.join(char if char.isalnum() or char in '._- ' else '_' for char in text)[:80]


def _shift_label(db, shift_id: str | None) -> tuple[str, str]:
    if not shift_id:
        return 'Turno', '-'
    try:
        row = get_shift(db, uuid.UUID(shift_id))
        segments = list(db.scalars(select(Segment).where(
            Segment.shift_id == row.id).order_by(Segment.sequence)))
    except (ValueError, TypeError):
        return 'Turno', '-'
    blocks = ' | '.join(
        f'{segment.start_time.strftime("%H:%M")}-{segment.end_time.strftime("%H:%M")}'
        for segment in segments)
    return row.name, blocks


def process_job(db, job: BulkExportJob, client) -> None:
    storage = _storage_root()
    with TemporaryDirectory(prefix=f'{job.id}-', dir=storage) as workspace:
        _write_job(db, job, client, Path(workspace), storage)


def _write_job(db, job, client, root: Path, storage: Path):
    incidents = list(job.incidents or [])
    service = ReportService(db, client)
    for entry in job.employee_plan:
        job.processed_count += 1
        employee_id = uuid.UUID(entry['employee_id'])
        try:
            report = service.report_range(employee_id, job.date_from, job.date_to)
            if not report.days:
                job.skipped_count += 1
                continue
            shift_name, shift_hours = _shift_label(db, entry.get('shift_id'))
            pdf_bytes = build_attendance_pdf(report, shift_name, shift_hours)
            folder = _safe_folder(entry.get('contract_type'))
            target_dir = root / folder
            target_dir.mkdir(parents=True, exist_ok=True)
            file_name = f"{employee_id}.pdf"
            (target_dir / file_name).write_bytes(pdf_bytes)
            job.generated_count += 1
        except Exception as exc:
            logger.exception('Bulk export failed for employee=%s job=%s', employee_id, job.id)
            job.error_count += 1
            incidents.append({'employee_id': entry['employee_id'], 'error': str(exc)[:300]})
        finally:
            db.commit()
    zip_path = storage / f'{job.id}.zip'
    temporary_zip = root / 'export.zip'
    with zipfile.ZipFile(temporary_zip, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for path in root.rglob('*.pdf'):
            archive.write(path, arcname=str(path.relative_to(root)))
    temporary_zip.replace(zip_path)
    job.zip_path = str(zip_path)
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