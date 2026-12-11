"""Justificativos de marcación biométrica (sin alterar el RAW)."""
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from app.attendance.models import (
    MarkJustification, MarkJustificationAudit, MarkJustificationEmployee,
)
from app.core.errors import problem
from app.shifts.employee_directory import active_shift_snapshot

SCOPE_ALL = 'all_active'
SCOPE_SHIFTS = 'shifts'
SCOPE_EMPLOYEES = 'employees'
SCOPE_TYPES = (SCOPE_ALL, SCOPE_SHIFTS, SCOPE_EMPLOYEES)


class MarkJustificationInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    starts_at: str
    ends_at: str
    reason: str = Field(min_length=1, max_length=500)
    scope_type: str
    shift_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    employee_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)
    is_active: bool = True


def parse_interval(starts_at: str, ends_at: str) -> tuple[datetime, datetime]:
    for label, value in (('inicial', starts_at), ('final', ends_at)):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise problem('invalid_mark_justification', f'Fecha/hora {label} inválida.', 422) from exc
        if parsed.tzinfo is not None or parsed.microsecond:
            raise problem('invalid_mark_justification',
                          f'Use hora local sin zona horaria para {label}.', 422)
    start = datetime.fromisoformat(starts_at)
    end = datetime.fromisoformat(ends_at)
    if end <= start:
        raise problem('invalid_mark_justification',
                      'La fecha/hora final debe ser posterior a la inicial.', 422)
    return start, end


def _audit(db, justification_id, action, actor_id, detail):
    db.add(MarkJustificationAudit(justification_id=justification_id, action=action,
                                  actor_user_id_external=actor_id, detail=detail))


def _resolve_recipients(client, db, scope_type: str, shift_ids: list[uuid.UUID],
                        employee_ids: list[uuid.UUID]) -> dict:
    if scope_type == SCOPE_ALL:
        recipients = set()
        page = 1
        total_pages = 1
        while page <= total_pages:
            rows, current, pages = client.list_employees(page=page, page_size=100, is_active=True)
            total_pages = max(pages, total_pages)
            if current != page:
                break
            recipients.update(str(row.id) for row in rows)
            page += 1
        return {'scope_type': scope_type, 'recipient_count': len(recipients),
                'recipients_preview': sorted(recipients)[:50]}

    if scope_type == SCOPE_SHIFTS:
        if not shift_ids:
            raise problem('invalid_mark_justification', 'Indique al menos un turno.', 422)
        shift_keys = {str(value) for value in shift_ids}
        snapshot = active_shift_snapshot(db)
        recipients = [employee_id for employee_id, info in snapshot.items()
                      if info.get('shift_id') in shift_keys]
        return {'scope_type': scope_type, 'shift_ids': sorted(shift_keys),
                'recipient_count': len(recipients), 'recipients_preview': sorted(recipients)[:50]}

    if scope_type == SCOPE_EMPLOYEES:
        if not employee_ids:
            raise problem('invalid_mark_justification', 'Indique al menos un funcionario.', 422)
        for employee_id in employee_ids:
            client.get_employee(employee_id)
        values = sorted({str(value) for value in employee_ids})
        return {'scope_type': scope_type, 'recipient_count': len(values),
                'recipients_preview': values[:50]}

    raise problem('invalid_mark_justification', 'El ámbito no es válido.', 422)


def _validate_scope(payload: MarkJustificationInput):
    if payload.scope_type not in SCOPE_TYPES:
        raise problem('invalid_mark_justification', 'El ámbito no es válido.', 422)


def _row_output(row: MarkJustification, employees: list[uuid.UUID] | None = None,
                recipient_count: int | None = None):
    return {
        'id': str(row.id),
        'recipient_count': recipient_count,
        'starts_at': row.starts_at.isoformat(sep='T', timespec='seconds'),
        'ends_at': row.ends_at.isoformat(sep='T', timespec='seconds'),
        'reason': row.reason,
        'scope_type': row.scope_type,
        'shift_ids': [str(value) for value in (row.scope_shift_ids or [])],
        'employee_ids': [str(value) for value in (employees or [])],
        'is_active': row.is_active,
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
        'voided_at': row.voided_at.isoformat() if row.voided_at else None,
    }


def _load_employees(db, justification_id):
    return list(db.scalars(select(MarkJustificationEmployee.employee_id_external).where(
        MarkJustificationEmployee.justification_id == justification_id)))


def _save_employees(db, justification_id, employee_ids: list[uuid.UUID]):
    db.execute(delete(MarkJustificationEmployee).where(
        MarkJustificationEmployee.justification_id == justification_id))
    for employee_id in set(employee_ids):
        db.add(MarkJustificationEmployee(
            justification_id=justification_id, employee_id_external=employee_id))


def _last_saved_recipient_counts(db, ids):
    if not ids:
        return {}
    rows = db.scalars(select(MarkJustificationAudit).where(
        MarkJustificationAudit.justification_id.in_(ids),
        MarkJustificationAudit.action.in_(('created', 'updated')),
    ).distinct(MarkJustificationAudit.justification_id).order_by(
        MarkJustificationAudit.justification_id,
        MarkJustificationAudit.created_at.desc(),
        MarkJustificationAudit.id.desc(),
    ))
    counts = {}
    for audit in rows:
        detail = audit.detail or {}
        snapshot = detail.get('recipients', detail)
        counts[audit.justification_id] = snapshot.get('recipient_count')
    return counts


def list_mark_justifications(db, *, date_from=None, date_to=None, active=None, page=1, page_size=50):
    if page < 1 or page_size < 1 or page_size > 200:
        raise problem('invalid_pagination', 'Página o tamaño inválido.', 422)
    query = select(MarkJustification).order_by(
        MarkJustification.starts_at.desc(), MarkJustification.created_at.desc())
    if date_from is not None:
        query = query.where(MarkJustification.ends_at >= datetime.combine(date_from, time.min))
    if date_to is not None:
        query = query.where(
            MarkJustification.starts_at < datetime.combine(date_to + timedelta(days=1), time.min))
    if active is not None:
        query = query.where(MarkJustification.is_active.is_(active))
    rows = list(db.scalars(query.offset((page - 1) * page_size).limit(page_size)))
    counts = _last_saved_recipient_counts(db, [row.id for row in rows])
    items = []
    for row in rows:
        employees = _load_employees(db, row.id) if row.scope_type == SCOPE_EMPLOYEES else None
        items.append(_row_output(row, employees, counts.get(row.id)))
    return items


def get_mark_justification(db, justification_id: uuid.UUID):
    row = db.get(MarkJustification, justification_id)
    if row is None:
        raise problem('mark_justification_not_found', 'El justificativo no existe.', 404)
    employees = _load_employees(db, row.id) if row.scope_type == SCOPE_EMPLOYEES else None
    counts = _last_saved_recipient_counts(db, [row.id])
    return _row_output(row, employees, counts.get(row.id))


def create_mark_justification(db, client, payload: MarkJustificationInput, actor_id: uuid.UUID):
    _validate_scope(payload)
    start, end = parse_interval(payload.starts_at, payload.ends_at)
    snapshot = _resolve_recipients(client, db, payload.scope_type, payload.shift_ids, payload.employee_ids)
    row = MarkJustification(
        starts_at=start, ends_at=end, reason=payload.reason.strip(),
        scope_type=payload.scope_type,
        scope_shift_ids=[str(value) for value in payload.shift_ids],
        is_active=payload.is_active,
        created_by_user_id_external=actor_id,
        updated_by_user_id_external=actor_id,
    )
    db.add(row)
    db.flush()
    if payload.scope_type == SCOPE_EMPLOYEES:
        _save_employees(db, row.id, payload.employee_ids)
    _audit(db, row.id, 'created', actor_id, snapshot)
    db.commit()
    return get_mark_justification(db, row.id)


def update_mark_justification(db, client, justification_id: uuid.UUID,
                              payload: MarkJustificationInput, actor_id: uuid.UUID):
    row = db.get(MarkJustification, justification_id)
    if row is None or not row.is_active:
        raise problem('mark_justification_not_found', 'El justificativo activo no existe.', 404)
    _validate_scope(payload)
    start, end = parse_interval(payload.starts_at, payload.ends_at)
    before = _row_output(row, _load_employees(db, row.id) if row.scope_type == SCOPE_EMPLOYEES else None)
    snapshot = _resolve_recipients(client, db, payload.scope_type, payload.shift_ids, payload.employee_ids)
    row.starts_at = start
    row.ends_at = end
    row.reason = payload.reason.strip()
    row.scope_type = payload.scope_type
    row.scope_shift_ids = [str(value) for value in payload.shift_ids]
    row.is_active = payload.is_active
    row.updated_by_user_id_external = actor_id
    row.updated_at = datetime.now(timezone.utc)
    if payload.scope_type == SCOPE_EMPLOYEES:
        _save_employees(db, row.id, payload.employee_ids)
    else:
        db.execute(delete(MarkJustificationEmployee).where(
            MarkJustificationEmployee.justification_id == row.id))
    after = _row_output(row, payload.employee_ids if payload.scope_type == SCOPE_EMPLOYEES else None)
    _audit(db, row.id, 'updated', actor_id, {'before': before, 'after': after, 'recipients': snapshot})
    db.commit()
    return get_mark_justification(db, row.id)


def void_mark_justification(db, justification_id: uuid.UUID, actor_id: uuid.UUID):
    row = db.get(MarkJustification, justification_id)
    if row is None or not row.is_active:
        raise problem('mark_justification_not_found', 'El justificativo activo no existe.', 404)
    row.is_active = False
    row.voided_by_user_id_external = actor_id
    row.voided_at = datetime.now(timezone.utc)
    row.updated_by_user_id_external = actor_id
    _audit(db, row.id, 'voided', actor_id, _row_output(row))
    db.commit()
    return get_mark_justification(db, row.id)


def _applies_to_employee(row: MarkJustification, employee_id: uuid.UUID, db, shift_id: str | None):
    if row.scope_type == SCOPE_ALL:
        return True
    if row.scope_type == SCOPE_SHIFTS:
        if not shift_id:
            return False
        return shift_id in {str(value) for value in (row.scope_shift_ids or [])}
    ids = {value for value in db.scalars(select(MarkJustificationEmployee.employee_id_external).where(
        MarkJustificationEmployee.justification_id == row.id))}
    return employee_id in ids


def active_for_employee(db, employee_id: uuid.UUID, start: date, end: date,
                        shift_snapshot: dict[str, dict[str, str]] | None = None):
    """Return {date: [MarkJustification]} overlapping the range for this employee."""
    range_start = datetime.combine(start, time.min)
    range_end = datetime.combine(end + timedelta(days=1), time.min)
    rows = list(db.scalars(select(MarkJustification).where(
        MarkJustification.is_active.is_(True),
        MarkJustification.starts_at < range_end,
        MarkJustification.ends_at > range_start,
    ).order_by(MarkJustification.starts_at)))
    if not rows:
        return {}
    employee_shift = None
    if shift_snapshot is None:
        shift_snapshot = active_shift_snapshot(db)
    assigned = shift_snapshot.get(str(employee_id))
    if assigned:
        employee_shift = assigned.get('shift_id')
    employee_rows = [row for row in rows if _applies_to_employee(row, employee_id, db, employee_shift)]
    grouped: dict[date, list[MarkJustification]] = defaultdict(list)
    current = start
    while current <= end:
        day_start = datetime.combine(current, time.min)
        day_end = day_start + timedelta(days=1)
        for row in employee_rows:
            if row.starts_at < day_end and row.ends_at > day_start:
                grouped[current].append(row)
        current += timedelta(days=1)
    return dict(grouped)