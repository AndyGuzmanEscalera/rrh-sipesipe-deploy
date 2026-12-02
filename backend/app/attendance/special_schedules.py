"""Institutional calendar: special schedules (jornadas especiales) per date.

The institutional rule is simple and explicit: an active special schedule for a
date always wins over the individual report configuration (jornada temporal) and
over the individual's configured shift for that same date. The reason is shown
in the day detail and it never counts as a penalty.
"""
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.core.errors import problem
from app.attendance.models import SpecialSchedule, SpecialScheduleAudit
from app.attendance.evaluation_models import (DaySchedule, EvaluationParameters,
                                              ExpectedEvent, EventKind, SpecialScheduleInfo)

SHIFT_SINGLE = 'single'
SHIFT_SPLIT = 'split'
SHIFT_TYPES = (SHIFT_SINGLE, SHIFT_SPLIT)


class SpecialScheduleInput(BaseModel):
    """Datos de una jornada institucional (alta o edición)."""
    date: date
    reason: str = Field(min_length=1, max_length=300)
    shift_type: str = 'single'
    entry_time: time
    exit_time: time
    second_entry_time: time | None = None
    second_exit_time: time | None = None
    entry_tolerance: int = Field(default=0, ge=0, le=1440)
    exit_tolerance: int = Field(default=0, ge=0, le=1440)
    second_entry_tolerance: int = Field(default=0, ge=0, le=1440)
    second_exit_tolerance: int = Field(default=0, ge=0, le=1440)
    is_active: bool = True


def _audit(db, schedule_id, action, actor_id, detail):
    db.add(SpecialScheduleAudit(schedule_id=schedule_id, action=action,
                                actor_user_id_external=actor_id, detail=detail))


def _validate(payload):
    """Shared validation for create and update."""
    if payload.shift_type not in SHIFT_TYPES:
        raise problem('invalid_special_schedule', 'El tipo de jornada no es valido.', 422)
    if not payload.reason or not payload.reason.strip():
        raise problem('special_schedule_reason_required', 'El motivo es obligatorio.', 422)
    if payload.shift_type == SHIFT_SINGLE:
        if payload.second_entry_time is not None or payload.second_exit_time is not None:
            raise problem('invalid_special_schedule',
                          'Una jornada de un solo turno no admite segundo ingreso ni segunda salida.', 422)
    else:
        if payload.second_entry_time is None or payload.second_exit_time is None:
            raise problem('invalid_special_schedule',
                          'Una jornada de dos turnos exige segundo ingreso y segunda salida.', 422)
    if payload.exit_time <= payload.entry_time:
        raise problem('invalid_special_schedule', 'La salida debe ser posterior al ingreso.', 422)
    if payload.second_entry_time is not None and payload.second_entry_time <= payload.exit_time:
        raise problem('invalid_special_schedule', 'El segundo ingreso debe ser posterior a la salida.', 422)
    if payload.second_exit_time is not None and payload.second_exit_time <= payload.second_entry_time:
        raise problem('invalid_special_schedule', 'La segunda salida debe ser posterior al segundo ingreso.', 422)


def list_schedules(db, date_from=None, date_to=None, active=None):
    query = select(SpecialSchedule).order_by(SpecialSchedule.date.desc(), SpecialSchedule.created_at.desc())
    if date_from is not None:
        query = query.where(SpecialSchedule.date >= date_from)
    if date_to is not None:
        query = query.where(SpecialSchedule.date <= date_to)
    if active is not None:
        query = query.where(SpecialSchedule.is_active.is_(active))
    return list(db.scalars(query))


def active_by_date(db, dates):
    """Return {date: SpecialSchedule} for the active schedules of the given dates."""
    if not dates:
        return {}
    rows = db.scalars(select(SpecialSchedule).where(
        SpecialSchedule.is_active.is_(True), SpecialSchedule.date.in_(list(dates))))
    return {row.date: row for row in rows}


def get_schedule(db, schedule_id):
    row = db.get(SpecialSchedule, schedule_id)
    if row is None:
        raise problem('special_schedule_not_found', 'La jornada institucional no existe.', 404)
    return row


def create_schedule(db, payload, actor_id):
    _validate(payload)
    data = payload.model_dump()
    row = SpecialSchedule(**data, created_by_user_id_external=actor_id,
                           updated_by_user_id_external=actor_id)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise problem('special_schedule_already_active',
                      'Ya existe una jornada institucional activa para esa fecha.', 409)
    _audit(db, row.id, 'created', actor_id, _snapshot(row))
    db.commit()
    return row


def update_schedule(db, schedule_id, payload, actor_id):
    row = get_schedule(db, schedule_id)
    _validate(payload)
    before = _snapshot(row)
    data = payload.model_dump()
    for key, value in data.items():
        setattr(row, key, value)
    row.updated_by_user_id_external = actor_id
    row.updated_at = datetime.now(timezone.utc)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise problem('special_schedule_already_active',
                      'Ya existe una jornada institucional activa para esa fecha.', 409)
    after = _snapshot(row)
    changes = {key: {'before': before.get(key), 'after': after.get(key)}
               for key in after if before.get(key) != after.get(key)}
    _audit(db, row.id, 'updated', actor_id, changes)
    db.commit()
    return row


def set_active(db, schedule_id, active, actor_id):
    row = get_schedule(db, schedule_id)
    if row.is_active == active:
        return row
    row.is_active = active
    row.updated_by_user_id_external = actor_id
    row.updated_at = datetime.now(timezone.utc)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise problem('special_schedule_already_active',
                      'Ya existe una jornada institucional activa para esa fecha.', 409)
    _audit(db, row.id, 'activated' if active else 'deactivated', actor_id, _snapshot(row))
    db.commit()
    return row


def delete_schedule(db, schedule_id, actor_id):
    """Hard delete is only allowed while the schedule was never applied."""
    row = get_schedule(db, schedule_id)
    audits = db.scalar(select(SpecialScheduleAudit.id).where(
        SpecialScheduleAudit.schedule_id == schedule_id,
        SpecialScheduleAudit.action != 'created').limit(1))
    if audits is not None:
        raise problem('special_schedule_in_use',
                      'La jornada institucional ya tiene historial; desactívela en lugar de eliminarla.', 409)
    db.delete(row)
    db.commit()


def _snapshot(row):
    return {'date': row.date.isoformat(), 'reason': row.reason, 'shift_type': row.shift_type,
            'entry_time': row.entry_time.strftime('%H:%M'), 'exit_time': row.exit_time.strftime('%H:%M'),
            'second_entry_time': row.second_entry_time.strftime('%H:%M') if row.second_entry_time else None,
            'second_exit_time': row.second_exit_time.strftime('%H:%M') if row.second_exit_time else None,
            'entry_tolerance': row.entry_tolerance, 'exit_tolerance': row.exit_tolerance,
            'second_entry_tolerance': row.second_entry_tolerance,
            'second_exit_tolerance': row.second_exit_tolerance,
            'is_active': row.is_active}


def schedule_info(row):
    return SpecialScheduleInfo(date=row.date, reason=row.reason, shift_type=row.shift_type,
                                entry_time=row.entry_time, exit_time=row.exit_time,
                                second_entry_time=row.second_entry_time, second_exit_time=row.second_exit_time,
                                entry_tolerance=row.entry_tolerance, exit_tolerance=row.exit_tolerance,
                                second_entry_tolerance=row.second_entry_tolerance,
                                second_exit_tolerance=row.second_exit_tolerance)


def evaluation_parameters(row, base: EvaluationParameters | None) -> EvaluationParameters | None:
    """Return the parameter snapshot effective for an institutional schedule."""
    if base is None:
        return None
    updates = {}
    if row.entry_tolerance is not None:
        updates['morning_entry_tolerance'] = row.entry_tolerance * 60
    if row.shift_type == SHIFT_SINGLE:
        if row.exit_tolerance is not None:
            updates['afternoon_exit_tolerance'] = row.exit_tolerance * 60
    else:
        if row.exit_tolerance is not None:
            updates['morning_exit_tolerance'] = row.exit_tolerance * 60
        if row.second_entry_tolerance is not None:
            updates['afternoon_entry_tolerance'] = row.second_entry_tolerance * 60
        if row.second_exit_tolerance is not None:
            updates['afternoon_exit_tolerance'] = row.second_exit_tolerance * 60
    return base.model_copy(update=updates)


def build_day_schedule(row, day):
    """Institutional schedule for a day: one or two working blocks."""
    if row.shift_type == SHIFT_SINGLE:
        kinds = (EventKind.MORNING_ENTRY, EventKind.FINAL_EXIT)
        clocks = (row.entry_time, row.exit_time)
    else:
        kinds = (EventKind.MORNING_ENTRY, EventKind.MORNING_EXIT,
                 EventKind.AFTERNOON_ENTRY, EventKind.FINAL_EXIT)
        clocks = (row.entry_time, row.exit_time, row.second_entry_time, row.second_exit_time)
    day_start = datetime.combine(day, time.min)
    day_end = datetime.combine(day, time(23, 59, 59))
    events = tuple(
        ExpectedEvent(kind=kind, expected_at=datetime.combine(day, clock),
                      window_start=max(day_start, datetime.combine(day, clock) - timedelta(hours=4)),
                      window_end=min(day_end, datetime.combine(day, clock) + timedelta(hours=4)))
        for kind, clock in zip(kinds, clocks))
    name = 'Jornada institucional (1 turno)' if row.shift_type == SHIFT_SINGLE else 'Jornada institucional (2 turnos)'
    return DaySchedule(day=day, shift_id=f'special-{row.id}', name=name, events=events)


def schedule_output(row):
    return {'id': str(row.id), 'date': row.date.isoformat(), 'reason': row.reason,
            'shift_type': row.shift_type, 'entry_time': row.entry_time.strftime('%H:%M'),
            'exit_time': row.exit_time.strftime('%H:%M'),
            'second_entry_time': row.second_entry_time.strftime('%H:%M') if row.second_entry_time else None,
            'second_exit_time': row.second_exit_time.strftime('%H:%M') if row.second_exit_time else None,
            'entry_tolerance': row.entry_tolerance or 0, 'exit_tolerance': row.exit_tolerance or 0,
            'second_entry_tolerance': row.second_entry_tolerance or 0,
            'second_exit_tolerance': row.second_exit_tolerance or 0,
            'is_active': row.is_active,
            'created_by_user_id_external': str(row.created_by_user_id_external) if row.created_by_user_id_external else None,
            'updated_by_user_id_external': str(row.updated_by_user_id_external) if row.updated_by_user_id_external else None,
            'created_at': row.created_at.isoformat() if row.created_at else None,
            'updated_at': row.updated_at.isoformat() if row.updated_at else None}
