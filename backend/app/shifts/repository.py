from datetime import date, datetime, time, timedelta

from sqlalchemy import or_, select

from app.attendance.evaluation_models import DaySchedule, EvaluationParameters, EventKind, ExpectedEvent
from app.core.clock import local_today
from app.core.errors import problem
from app.shifts.management import get_shift
from app.shifts.models import Assignment, CalendarDay, Segment, Shift


def active_on(row, day):
    return row.valid_from <= day and (row.valid_to is None or day <= row.valid_to)


def segments_for_day(segments, day: date):
    """Bloques vigentes en el día; si el alta técnica es posterior, usa la definición del turno."""
    if not segments:
        return ()
    by_sequence: dict[int, Segment] = {}
    for segment in segments:
        if active_on(segment, day):
            by_sequence[segment.sequence] = segment
    if by_sequence:
        return tuple(segment for _, segment in sorted(by_sequence.items()))
    revision_dates = sorted({segment.valid_from for segment in segments if segment.valid_from <= day})
    revision = revision_dates[-1] if revision_dates else min(segment.valid_from for segment in segments)
    revision_blocks = [segment for segment in segments if segment.valid_from == revision]
    return tuple(sorted(revision_blocks, key=lambda segment: segment.sequence))


def habitual_fallback_assignment(assignments, *, today: date | None = None):
    """Asignación habitual permanente de respaldo (vigente hoy o abierta más reciente)."""
    if not assignments:
        return None
    day = today or local_today()
    active_today = [row for row in assignments if active_on(row, day)]
    if len(active_today) == 1:
        return active_today[0]
    if len(active_today) > 1:
        active_today.sort(key=lambda row: row.valid_from, reverse=True)
        return active_today[0]
    candidates = [
        row for row in assignments
        if row.valid_to is None or row.valid_to >= day
    ]
    if not candidates:
        candidates = list(assignments)
    candidates.sort(key=lambda row: row.valid_from, reverse=True)
    return candidates[0]


def assignment_shift_for_day(assignments, day: date, *, today: date | None = None):
    """Turno del día: asignación histórica vigente o habitual de respaldo."""
    active = [row for row in assignments if active_on(row, day)]
    if len(active) == 1:
        return active[0].shift_id
    if len(active) > 1:
        active.sort(key=lambda row: row.valid_from, reverse=True)
        return active[0].shift_id
    fallback = habitual_fallback_assignment(assignments, today=today)
    return fallback.shift_id if fallback is not None else None


def workday_event(day, kind, clock):
    moment = datetime.combine(day, clock)
    return ExpectedEvent(kind=kind, expected_at=moment,
                         window_start=max(datetime.combine(day, time.min), moment - timedelta(hours=4)),
                         window_end=min(datetime.combine(day, time(23, 59, 59)), moment + timedelta(hours=4)))


class ShiftRepository:
    def __init__(self, db):
        self.db = db
        self.last_shift_role_meta: dict = {}

    def current_assignment_shift_id(self, employee_id, *, as_of: date | None = None):
        """Turno asignado al funcionario en la fecha indicada (por defecto hoy)."""
        day = as_of or local_today()
        rows = list(self.db.scalars(select(Assignment).where(
            Assignment.funcionario_id_external == employee_id,
            Assignment.valid_from <= day,
            or_(Assignment.valid_to.is_(None), Assignment.valid_to >= day),
        )))
        if len(rows) != 1:
            return None
        return rows[0].shift_id

    def _calendar_map(self, employee_id, start, end):
        return {row.date: row for row in self.db.scalars(select(CalendarDay).where(
            CalendarDay.funcionario_id_external == employee_id,
            CalendarDay.date.between(start, end),
        ))}

    def evaluation_report_schedules(self, employee_id, dates, *, shift_id=None, surrounding=None):
        """Horario por día: asignación habitual histórica, override explícito o rol de turno."""
        span = surrounding if surrounding is not None else dates
        if shift_id is not None:
            templates, configured = self.template_schedules(shift_id, span)
            calendar = self._calendar_map(employee_id, span[0], span[-1])
            missing = ('employee_shift_source',)
            result = {}
            for day in span:
                entry = calendar.get(day)
                if entry is not None and not entry.is_working:
                    result[day] = (
                        DaySchedule(day=day, shift_id='nonworking', name='Día no laborable confirmado'),
                        (),
                    )
                else:
                    result[day] = templates[day]
        else:
            result, configured = self.report_schedules(employee_id, span)
        from app.shift_roles.resolution import ShiftRoleResolver

        result, role_names, meta = ShiftRoleResolver(self.db).apply_to_schedules(employee_id, span, result)
        self.last_shift_role_meta = meta
        names = dict.fromkeys(configured)
        for day in span:
            schedule, _ = result.get(day, (None, ()))
            if schedule is not None and schedule.shift_id != 'nonworking' and schedule.name:
                names[schedule.name] = None
        if role_names:
            for name in role_names:
                names[name] = None
        return result, tuple(names)

    def schedule(self, employee_id, day):
        schedules, _ = self.evaluation_report_schedules(employee_id, [day])
        return schedules[day]

    def template_schedules(self, shift_id, dates):
        shift = get_shift(self.db, shift_id)
        if not shift.is_active:
            raise problem('inactive_shift', 'Seleccione un turno activo.', 422)
        segments = tuple(
            self.db.scalars(
                select(Segment).where(Segment.shift_id == shift_id).order_by(Segment.sequence, Segment.valid_from)
            )
        )
        configured: dict[str, None] = {}
        days: dict = {}
        for day in dates:
            blocks = segments_for_day(segments, day)
            if not blocks:
                days[day] = (None, ('employee_shift_source',))
                continue
            name = (blocks[0].schedule_name if blocks[0].schedule_name else None) or shift.name
            configured[name] = None
            days[day] = self._schedule_for(day, shift, name, blocks)
        if not any(entry[0] is not None for entry in days.values()):
            raise problem('empty_shift', 'El turno no tiene un horario configurado.', 422)
        return days, tuple(configured)

    def report_schedules(self, employee_id, dates):
        start, end = dates[0], dates[-1]
        today = local_today()
        calendar = {row.date: row for row in self.db.scalars(select(CalendarDay).where(
            CalendarDay.funcionario_id_external == employee_id, CalendarDay.date.between(start, end)))}
        assignments = tuple(self.db.scalars(select(Assignment).where(
            Assignment.funcionario_id_external == employee_id,
            or_(Assignment.valid_to.is_(None), Assignment.valid_to >= start),
        ).order_by(Assignment.valid_from)))
        ids = {assignment.shift_id for assignment in assignments}
        fallback = habitual_fallback_assignment(assignments, today=today)
        if fallback is not None:
            ids.add(fallback.shift_id)
        if not ids:
            return {day: (None, ('employee_shift_source',)) for day in dates}, ()
        shifts = {row.id: row for row in self.db.scalars(select(Shift).where(Shift.id.in_(ids)))}
        segments_by_shift = {}
        for segment in self.db.scalars(
            select(Segment).where(Segment.shift_id.in_(ids)).order_by(Segment.sequence, Segment.valid_from),
        ):
            segments_by_shift.setdefault(segment.shift_id, []).append(segment)

        result = {}
        configured_names = {}
        for day in dates:
            entry = calendar.get(day)
            shift_id = assignment_shift_for_day(assignments, day, today=today)
            shift = shifts.get(shift_id) if shift_id is not None else None
            blocks = ()
            name = None
            if shift is not None and shift.is_active:
                blocks = segments_for_day(segments_by_shift.get(shift.id, ()), day)
                if blocks:
                    name = (blocks[0].schedule_name if blocks[0].schedule_name else None) or shift.name
                    configured_names[name] = None
            if entry is not None and not entry.is_working:
                result[day] = DaySchedule(day=day, shift_id='nonworking', name='Día no laborable confirmado'), ()
            elif not blocks:
                result[day] = None, ('employee_shift_source',)
            else:
                result[day] = self._schedule_for(day, shift, name, blocks)
        return result, tuple(configured_names)

    @staticmethod
    def _schedule_for(day, shift, name, segments):
        cross_day = any(segment.ends_next_day for segment in segments)
        if cross_day and any(segment.entry_tolerance is None for segment in segments):
            return None, ('overnight_shift_policy',)
        try:
            events = []
            for segment in segments:
                for key, clock, next_day in (
                    (segment.entry_kind, segment.start_time, segment.starts_next_day),
                    (segment.exit_kind, segment.end_time, segment.ends_next_day),
                ):
                    kind = EventKind(key)
                    if segment.entry_tolerance is None:
                        lower, upper = (datetime.combine(day, time.fromisoformat(value) if isinstance(value, str) else value)
                                        for value in shift.windows[key])
                        events.append(ExpectedEvent(kind=kind, expected_at=datetime.combine(day, clock),
                                                    window_start=lower, window_end=upper))
                    elif cross_day:
                        moment = datetime.combine(day + timedelta(days=int(next_day)), clock)
                        events.append(ExpectedEvent(kind=kind, expected_at=moment,
                                                    window_start=moment - timedelta(hours=4),
                                                    window_end=moment + timedelta(hours=4)))
                    else:
                        events.append(workday_event(day, kind, clock))
            tolerances = tuple(segment.entry_tolerance for segment in segments) if all(
                segment.entry_tolerance is not None for segment in segments) else ()
            return DaySchedule(day=day, shift_id=str(shift.id), name=name,
                               events=tuple(events), entry_tolerances=tolerances, cross_day=cross_day), ()
        except (ValueError, KeyError):
            return None, ('association_windows',)


def resolve_evaluation_shift_id(db, employee_id, override=None, *, as_of: date | None = None):
    """Turno usado para evaluar un informe: override explícito o asignación en la fecha."""
    if override is not None:
        return override
    return ShiftRepository(db).current_assignment_shift_id(employee_id, as_of=as_of)


def effective_parameters(schedule, base, tolerances=None):
    if tolerances is None:
        tolerances = schedule.entry_tolerances if schedule else ()
    if base is None and not tolerances:
        return None
    values = dict(morning_entry_tolerance=0, afternoon_entry_tolerance=0,
                  minimum_return_interval=0, duplicate_window=0)
    if base is not None:
        values.update(base.model_dump())
    values.update(morning_exit_tolerance=0, afternoon_exit_tolerance=0)
    for name, minutes in zip(('morning_entry_tolerance', 'afternoon_entry_tolerance'), tolerances):
        if minutes is not None:
            values[name] = minutes * 60
    return EvaluationParameters(**values)
