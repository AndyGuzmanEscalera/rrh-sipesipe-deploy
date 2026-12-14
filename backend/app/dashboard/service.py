"""Estadísticas agregadas para el panel RRHH (una evaluación por funcionario/periodo)."""
from __future__ import annotations

import time
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from threading import Lock

from sqlalchemy import func, select

from app.attendance.evaluation_models import DayStatus, IncidentType, Severity
from app.attendance.exit_auth_reasons import reason_label
from app.attendance.models import (
    BulkExportJob, ExitAuthorization, MarkJustification, SpecialSchedule, WorkdayActivationAudit,
)
from app.biometric.models import Sync
from app.biometric.storage import sync_output
from app.core.clock import local_today
from app.core.config import get_settings
from app.core.errors import problem
from app.reports.service import ReportService
from app.shifts.employee_directory import active_shift_snapshot
from app.shifts.models import Shift

_CACHE: dict[tuple, tuple[float, int, dict]] = {}
_CACHE_LOCK = Lock()
_CACHE_TTL = 120.0
MAX_RANGE_DAYS = 367


def _cache_get(key, activation_count):
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            return None
        expires, cached_count, payload = entry
        if time.monotonic() > expires or cached_count != activation_count:
            _CACHE.pop(key, None)
            return None
        return payload


def _cache_set(key, activation_count, payload):
    with _CACHE_LOCK:
        _CACHE[key] = (time.monotonic() + _CACHE_TTL, activation_count, payload)


def _validate_range(date_from: date, date_to: date):
    if date_from > date_to or (date_to - date_from).days > MAX_RANGE_DAYS:
        raise problem('invalid_dashboard_range', 'Seleccione un rango de hasta 367 días.', 422)


def _list_active_employees(client):
    employees = []
    page = 1
    total_pages = 1
    while page <= total_pages:
        rows, current, pages = client.list_employees(page=page, page_size=100, is_active=True)
        total_pages = max(pages, total_pages)
        if current != page:
            break
        employees.extend(rows)
        page += 1
    return employees


def _contract_bucket(contract_type: str | None) -> str:
    if not contract_type:
        return 'sin_contrato'
    return contract_type.strip().lower() or 'sin_contrato'


def _aggregate_attendance(client, db, employees, start: date, end: date):
    today = local_today()
    service = ReportService(db, client)
    daily = defaultdict(lambda: {'normal': 0, 'with_incidents': 0, 'confirmed_absence': 0})
    incident_counts = Counter()
    missing_justified = 0
    missing_unjustified = 0
    late_seconds = 0
    early_seconds = 0
    overtime_seconds = 0
    regular_days = 0
    incident_days = 0
    absence_days = 0
    evaluated = 0
    skipped = 0

    for employee in employees:
        employee_id = employee.id
        try:
            report = service.report_range(employee_id, start, min(end, today), employee=employee)
        except Exception:
            skipped += 1
            continue
        if not report.days:
            skipped += 1
            continue
        evaluated += 1
        for day in report.days:
            day_date = day.date
            if day_date > today or day.status == DayStatus.IN_PROGRESS:
                continue
            justified_missing = {
                assessment.expected.kind.value
                for assessment in day.events
                if assessment.biometric_justified
            }
            for incident in day.incidents:
                if incident.severity is Severity.INFO:
                    continue
                key = incident.type.value
                if incident.type is IncidentType.MISSING_MARK:
                    kind = getattr(incident.event_kind, 'value', incident.event_kind)
                    if kind and kind in justified_missing:
                        missing_justified += 1
                        continue
                    missing_unjustified += 1
                    key = 'missing_mark_unjustified'
                incident_counts[key] += 1

            has_absence = any(
                incident.type is IncidentType.ABSENCE and incident.severity is Severity.ANOMALY
                for incident in day.incidents)
            if has_absence and day.status is DayStatus.ANOMALY:
                daily[day_date.isoformat()]['confirmed_absence'] += 1
                absence_days += 1
            elif day.status in (DayStatus.OBSERVATION, DayStatus.ANOMALY):
                daily[day_date.isoformat()]['with_incidents'] += 1
                incident_days += 1
            elif day.status in (DayStatus.NORMAL, DayStatus.JUSTIFIED):
                daily[day_date.isoformat()]['normal'] += 1
                regular_days += 1

            late_seconds += day.late_seconds or 0
            early_seconds += day.early_exit_seconds or 0
            overtime_seconds += day.overtime_seconds or 0

    trend = []
    current = start
    while current <= end:
        key = current.isoformat()
        row = daily[key]
        trend.append({'date': key, **row})
        current += timedelta(days=1)

    return {
        'evaluated_employees': evaluated,
        'skipped_employees': skipped,
        'regular_employee_days': regular_days,
        'incident_employee_days': incident_days,
        'confirmed_absence_employee_days': absence_days,
        'daily_trend': trend,
        'incidents': [
            {'type': name, 'count': count}
            for name, count in incident_counts.most_common()
        ],
        'missing_marks': {
            'justified': missing_justified,
            'unjustified': missing_unjustified,
        },
        'totals': {
            'late_seconds': late_seconds,
            'early_exit_seconds': early_seconds,
            'overtime_seconds': overtime_seconds,
        },
    }


def build_overview(db, client, date_from: date, date_to: date, *, actor_id=None) -> dict:
    _validate_range(date_from, date_to)
    activation_count = db.scalar(select(func.count()).select_from(WorkdayActivationAudit).where(
        WorkdayActivationAudit.day.between(date_from, date_to)))
    cache_key = (str(actor_id), str(date_from), str(date_to))
    cached = _cache_get(cache_key, activation_count)
    if cached is not None:
        return cached

    employees = _list_active_employees(client)
    snapshot = active_shift_snapshot(db)
    by_contract = Counter()
    employees_with_shift: list = []
    with_shift = 0
    without_shift = 0
    for employee in employees:
        by_contract[_contract_bucket(employee.contract_type)] += 1
        assigned = snapshot.get(str(employee.id))
        if assigned:
            with_shift += 1
            employees_with_shift.append(employee)
        else:
            without_shift += 1

    shift_ids = {uuid.UUID(row['shift_id']) for row in snapshot.values()}
    shift_names = {}
    if shift_ids:
        shift_names = {
            row.id: row.name for row in db.scalars(select(Shift).where(Shift.id.in_(shift_ids)))
        }
    by_shift = Counter()
    for row in snapshot.values():
        by_shift[row['shift_id']] += 1

    range_start = datetime.combine(date_from, datetime.min.time())
    range_end = datetime.combine(date_to + timedelta(days=1), datetime.min.time())

    exit_slips = list(db.scalars(select(ExitAuthorization).where(
        ExitAuthorization.is_active.is_(True),
        ExitAuthorization.authorized_from < range_end,
        ExitAuthorization.authorized_to > range_start,
    )))
    exit_by_reason = Counter()
    for row in exit_slips:
        code = row.reason_code or 'other'
        exit_by_reason[reason_label(code, row.reason)] += 1

    justifications = db.scalar(select(func.count()).select_from(MarkJustification).where(
        MarkJustification.is_active.is_(True),
        MarkJustification.starts_at < range_end,
        MarkJustification.ends_at > range_start,
    )) or 0

    active_exit_count = db.scalar(select(func.count()).select_from(ExitAuthorization).where(
        ExitAuthorization.is_active.is_(True))) or 0

    active_just_count = db.scalar(select(func.count()).select_from(MarkJustification).where(
        MarkJustification.is_active.is_(True))) or 0

    special_events = db.scalar(select(func.count()).select_from(SpecialSchedule).where(
        SpecialSchedule.is_active.is_(True),
        SpecialSchedule.date.between(date_from, date_to),
    )) or 0

    exports_completed = db.scalar(select(func.count()).select_from(BulkExportJob).where(
        BulkExportJob.status.in_(('completed', 'completed_with_issues')),
        BulkExportJob.finished_at.is_not(None),
        func.date(BulkExportJob.finished_at) >= date_from,
        func.date(BulkExportJob.finished_at) <= date_to,
    )) or 0

    exports_processing = db.scalar(select(func.count()).select_from(BulkExportJob).where(
        BulkExportJob.status.in_(('pending', 'processing')),
    )) or 0

    device_id = get_settings().biometric_device_id
    last_sync = db.scalar(select(Sync).where(
        Sync.device_id == device_id, Sync.origin == 'SOURCE_API',
    ).order_by(Sync.created_at.desc(), Sync.id.desc()).limit(1))

    attendance = _aggregate_attendance(
        client, db, employees_with_shift, date_from, date_to)

    payload = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'cache_ttl_seconds': int(_CACHE_TTL),
        'period': {'date_from': date_from.isoformat(), 'date_to': date_to.isoformat()},
        'roster': {
            'active_employees': len(employees),
            'with_shift': with_shift,
            'without_shift': without_shift,
            'by_contract': [
                {'contract_type': key, 'count': value}
                for key, value in sorted(by_contract.items(), key=lambda item: -item[1])
            ],
        },
        'by_shift': [
            {
                'shift_id': shift_id,
                'shift_name': shift_names.get(uuid.UUID(shift_id), 'Turno'),
                'count': count,
            }
            for shift_id, count in sorted(by_shift.items(), key=lambda item: -item[1])
        ],
        'attendance': attendance,
        'exit_slips_in_period': len(exit_slips),
        'exit_slips_by_reason': [
            {'reason': reason, 'count': count}
            for reason, count in exit_by_reason.most_common()
        ],
        'admin': {
            'active_exit_slips': active_exit_count,
            'active_justifications': active_just_count,
            'special_schedules_in_period': special_events,
            'exports_completed_in_period': exports_completed,
            'exports_processing': exports_processing,
            'justifications_in_period': justifications,
        },
        'biometric': {
            'latest': sync_output(last_sync) if last_sync else None,
        },
    }
    _cache_set(cache_key, activation_count, payload)
    return payload
