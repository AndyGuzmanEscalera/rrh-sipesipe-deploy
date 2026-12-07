from datetime import date, time, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import distinct, func, or_, select, text

from app.attendance.evaluation_models import EventKind
from app.core.clock import local_today
from app.core.errors import problem
from app.shifts.models import Assignment, AssignmentAudit, Segment, Shift, ShiftAudit


class ShiftBlock(BaseModel):
    model_config = ConfigDict(extra='forbid')
    entry_time: time
    exit_time: time
    starts_next_day: bool = False
    ends_next_day: bool = False
    entry_tolerance: int = Field(default=0, strict=True, ge=0, le=1440)

    @model_validator(mode='after')
    def valid_hours(self):
        if any(clock.tzinfo or clock.second or clock.microsecond
               for clock in (self.entry_time, self.exit_time)) or (
                   (self.starts_next_day, self.entry_time) >= (self.ends_next_day, self.exit_time)):
            raise ValueError('Use horas HH:mm y una salida posterior a la entrada.')
        return self


class ManagedShiftInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    blocks: list[ShiftBlock] = Field(min_length=1, max_length=2)

    @model_validator(mode='after')
    def chronological(self):
        first, last = self.blocks[0], self.blocks[-1]
        if first.starts_next_day or (last.ends_next_day and last.exit_time >= first.entry_time):
            raise ValueError('El horario debe empezar el mismo día y durar menos de 24 horas.')
        if len(self.blocks) == 2 and (first.ends_next_day, first.exit_time) >= (
                last.starts_next_day, last.entry_time):
            raise ValueError('La segunda entrada debe ser posterior a la primera salida.')
        return self


class ShiftState(BaseModel):
    is_active: bool


class ChangeAssignment(BaseModel):
    shift_id: UUID | None
    effective_from: date | None = None


def lock_shift_writes(db):
    db.execute(text('SELECT pg_advisory_xact_lock(73611001)'))


def overlaps(start, end):
    return Assignment.valid_from <= end, or_(Assignment.valid_to.is_(None), Assignment.valid_to >= start)


def shift_catalog(db, query=None, active=None, shift_id=None):
    statement = select(Shift).order_by(func.lower(Shift.name), Shift.id)
    if query:
        statement = statement.where(or_(Shift.name.icontains(query, autoescape=True),
                                        Shift.description.icontains(query, autoescape=True)))
    if active is not None:
        statement = statement.where(Shift.is_active.is_(active))
    if shift_id is not None:
        statement = statement.where(Shift.id == shift_id)
    shifts = list(db.scalars(statement))
    ids = [shift.id for shift in shifts]
    if not ids:
        return []
    counts = dict(db.execute(select(Assignment.shift_id, func.count(distinct(Assignment.funcionario_id_external)))
                  .where(Assignment.shift_id.in_(ids), *overlaps(local_today(), local_today()))
                  .group_by(Assignment.shift_id)).all())
    by_shift = {}
    for block in db.scalars(select(Segment).where(Segment.shift_id.in_(ids))
                            .order_by(Segment.valid_from.desc(), Segment.sequence)):
        blocks = by_shift.setdefault(block.shift_id, [])
        if all(previous.sequence != block.sequence for previous in blocks):
            blocks.append(block)
    result = []
    for shift in shifts:
        blocks = by_shift.get(shift.id, [])
        managed = next((block for block in blocks if block.schedule_name is not None), None)
        if managed is not None:
            blocks = [block for block in blocks if block.valid_from == managed.valid_from]
        result.append(dict(id=shift.id, name=shift.name, description=shift.description,
                           is_active=shift.is_active, valid_from=shift.valid_from,
                           valid_to=shift.valid_to,
                           schedule_effective_from=managed.valid_from if managed else shift.valid_from,
                           shift_type='split' if len(blocks) == 2 else 'single',
                           assigned_count=counts.get(shift.id, 0),
                           blocks=[dict(entry_time=block.start_time.isoformat(timespec='minutes'),
                                        exit_time=block.end_time.isoformat(timespec='minutes'),
                                        starts_next_day=block.starts_next_day,
                                        ends_next_day=block.ends_next_day,
                                        entry_tolerance=block.entry_tolerance)
                                   for block in sorted(blocks, key=lambda item: item.sequence)]))
    return result


def get_shift(db, shift_id):
    row = db.get(Shift, shift_id)
    if row is None:
        raise problem('shift_not_found', 'El turno no existe.', 404)
    return row


def save_shift(db, payload, actor_id, shift_id=None):
    lock_shift_writes(db)
    today = local_today()
    if shift_id is None:
        effective = today
        row = Shift(name=payload.name, description=payload.description, valid_from=effective, windows={})
        db.add(row)
        db.flush()
        before = None
    else:
        row = get_shift(db, shift_id)
        before = shift_catalog(db, shift_id=row.id)[0]
        effective = max(today + timedelta(days=1), row.valid_from)
        if row.valid_to and row.valid_to < effective:
            raise problem('shift_expired', 'El turno termina antes de la nueva vigencia.', 409)
        for block in db.scalars(select(Segment).where(Segment.shift_id == row.id)):
            if block.schedule_name is None:
                block.schedule_name = row.name
            if block.valid_to is not None and block.valid_to < effective:
                continue
            if block.valid_from < effective:
                block.valid_to = effective - timedelta(days=1)
            else:
                db.delete(block)
        db.flush()
        row.name = payload.name
        row.description = payload.description
    roles = [(EventKind.MORNING_ENTRY, EventKind.FINAL_EXIT)] if len(payload.blocks) == 1 else [
        (EventKind.MORNING_ENTRY, EventKind.MORNING_EXIT),
        (EventKind.AFTERNOON_ENTRY, EventKind.FINAL_EXIT),
    ]
    for index, (block, (entry, exit_)) in enumerate(zip(payload.blocks, roles), start=1):
        db.add(Segment(shift_id=row.id, sequence=index, start_time=block.entry_time,
                       end_time=block.exit_time, entry_kind=entry.value, exit_kind=exit_.value,
                       starts_next_day=block.starts_next_day, ends_next_day=block.ends_next_day,
                       valid_from=effective, valid_to=row.valid_to,
                       entry_tolerance=block.entry_tolerance, schedule_name=payload.name))
    if before is not None:
        before = {key: value for key, value in before.items()
                  if key in ('name', 'description', 'blocks')}
    db.add(ShiftAudit(shift_id=row.id, actor_user_id_external=actor_id,
                      action='created' if shift_id is None else 'updated',
                      detail={'before': before, 'after': payload.model_dump(mode='json'),
                              'effective_from': effective.isoformat()}))
    catalog_id = row.id
    db.commit()
    return shift_catalog(db, shift_id=catalog_id)[0]


def set_shift_active(db, shift_id, active, actor_id):
    lock_shift_writes(db)
    row = get_shift(db, shift_id)
    if row.is_active != active:
        row.is_active = active
        db.add(ShiftAudit(shift_id=row.id, actor_user_id_external=actor_id,
                          action='activated' if active else 'deactivated', detail={'is_active': active}))
    db.commit()
    return shift_catalog(db, shift_id=shift_id)[0]


def change_assignment(db, employee_id, payload, actor_id):
    lock_shift_writes(db)
    today = local_today()
    existing = list(db.scalars(select(Assignment).where(
        Assignment.funcionario_id_external == employee_id, *overlaps(today, date.max))))
    current = next((row for row in existing if row.valid_from <= today), None)
    effective = payload.effective_from or (today + timedelta(days=1) if existing else today)
    if effective < today or (effective == today and current is not None):
        raise problem('historical_assignment_locked', 'Cambie el turno vigente a partir de mañana.', 409)
    if payload.shift_id:
        shift = get_shift(db, payload.shift_id)
        if not shift.is_active or shift.valid_from > effective or (shift.valid_to and shift.valid_to < effective):
            raise problem('invalid_shift', 'El turno no está activo o vigente para esa fecha.', 422)
    else:
        shift = None
    if (shift is not None and len(existing) == 1 and current is not None
            and current.shift_id == shift.id and current.valid_to == shift.valid_to):
        return
    matching = next((row for row in existing if row.valid_from == effective), None)
    if (shift is not None and matching is not None and matching.shift_id == shift.id
            and matching.valid_to == shift.valid_to and all(row.valid_from <= effective for row in existing)):
        return
    affected = [row for row in existing if row.valid_to is None or row.valid_to >= effective]
    if not affected and shift is None:
        return
    previous = [dict(id=str(row.id), shift_id=str(row.shift_id),
                     valid_from=row.valid_from.isoformat(),
                     valid_to=row.valid_to.isoformat() if row.valid_to else None) for row in affected]
    # Past effective dates remain queryable. Replaced future plans remain in the audit.
    for row in affected:
        if row.valid_from >= effective:
            db.delete(row)
        else:
            row.valid_to = effective - timedelta(days=1)
    if shift is not None:
        db.add(Assignment(funcionario_id_external=employee_id, shift_id=shift.id,
                          valid_from=effective, valid_to=shift.valid_to, assigned_by_user_id_external=actor_id))
    db.add(AssignmentAudit(funcionario_id_external=employee_id, actor_user_id_external=actor_id,
                           detail=dict(previous=previous, effective_from=effective.isoformat(),
                                       shift_id=str(shift.id) if shift else None)))
    db.commit()
