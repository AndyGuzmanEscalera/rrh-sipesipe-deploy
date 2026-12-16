from datetime import date, datetime, time, timedelta

from sqlalchemy import or_, select

from app.attendance.evaluation_models import DaySchedule, EvaluationParameters, EventKind, ExpectedEvent
from app.core.clock import local_today
from app.core.errors import problem
from app.shifts.management import get_shift
from app.shifts.models import Assignment, CalendarDay, Segment, Shift
from app.shifts.working_weekdays import shift_applies_on_date


def active_on(row, day):
    return row.valid_from <= day and (row.valid_to is None or day <= row.valid_to)


def workday_event(day, kind, clock):
    moment = datetime.combine(day, clock)
    return ExpectedEvent(kind=kind, expected_at=moment,
                         window_start=max(datetime.combine(day, time.min), moment - timedelta(hours=4)),
                         window_end=min(datetime.combine(day, time(23, 59, 59)), moment + timedelta(hours=4)))


def _nonworking_schedule(day: date) -> tuple[DaySchedule, tuple[str, ...]]:
    return (DaySchedule(day=day, shift_id='nonworking', name='Día no laborable confirmado'), ())


class ShiftRepository:
    def __init__(self, db):
        self.db = db

    def current_assignment_shift_id(self, employee_id, *, as_of: date | None = None):
        """Turno único vigente hoy; usado para evaluar informes (no histórico por fecha)."""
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
        """Aplica el turno indicado (o el vigente hoy) a todas las fechas del informe."""
        span = surrounding if surrounding is not None else dates
        start, end = span[0], span[-1]
        calendar = self._calendar_map(employee_id, start, end)
        resolved = shift_id if shift_id is not None else self.current_assignment_shift_id(employee_id)
        templates = {}
        configured: tuple[str, ...] = ()
        templates: dict = {}
        shift_row = get_shift(self.db, resolved) if resolved is not None else None
        if resolved is not None:
            templates, configured = self.template_schedules(resolved, span)
        result = {}
        missing = ('employee_shift_source',)
        for day in span:
            entry = calendar.get(day)
            if resolved is None:
                result[day] = None, missing
            elif entry is not None and not entry.is_working:
                result[day] = _nonworking_schedule(day)
            elif shift_row is not None and shift_applies_on_date(shift_row, day, entry):
                result[day] = templates[day]
            else:
                result[day] = _nonworking_schedule(day)
        return result, configured

    def schedule(self, employee_id, day):
        schedules, _ = self.evaluation_report_schedules(employee_id, [day])
        return schedules[day]

    def template_schedules(self, shift_id, dates):
        shift = get_shift(self.db, shift_id)
        if not shift.is_active:
            raise problem('inactive_shift', 'Seleccione un turno activo.', 422)
        blocks = {}
        for segment in self.db.scalars(select(Segment).where(Segment.shift_id == shift_id)
                                       .order_by(Segment.valid_from.desc(), Segment.sequence)):
            blocks.setdefault(segment.sequence, segment)
        latest = next((segment for segment in blocks.values() if segment.schedule_name is not None), None)
        segments = tuple(segment for _, segment in sorted(blocks.items())
                         if latest is None or segment.valid_from == latest.valid_from)
        if not segments:
            raise problem('empty_shift', 'El turno no tiene un horario configurado.', 422)
        return ({day: self._schedule_for(day, shift, shift.name, segments) for day in dates},
                (shift.name,))

    def report_schedules(self, employee_id, dates):
        start, end = dates[0], dates[-1]
        calendar = {row.date: row for row in self.db.scalars(select(CalendarDay).where(
            CalendarDay.funcionario_id_external == employee_id, CalendarDay.date.between(start, end)))}
        assignments = tuple(self.db.scalars(select(Assignment).where(
            Assignment.funcionario_id_external == employee_id, Assignment.valid_from <= end,
            or_(Assignment.valid_to.is_(None), Assignment.valid_to >= start))))
        ids = {assignment.shift_id for assignment in assignments}
        shifts = {row.id: row for row in self.db.scalars(select(Shift).where(Shift.id.in_(ids)))}
        segments_by_shift = {}
        for segment in self.db.scalars(select(Segment).where(
                Segment.shift_id.in_(ids), Segment.valid_from <= end,
                or_(Segment.valid_to.is_(None), Segment.valid_to >= start)).order_by(Segment.sequence)):
            segments_by_shift.setdefault(segment.shift_id, []).append(segment)

        result = {}
        configured_names = {}
        for day in dates:
            entry = calendar.get(day)
            active = [row for row in assignments if active_on(row, day)]
            shift = shifts.get(active[0].shift_id) if len(active) == 1 else None
            blocks = ()
            if shift is not None and active_on(shift, day):
                blocks = tuple(block for block in segments_by_shift.get(shift.id, ()) if active_on(block, day))
                name = (blocks[0].schedule_name if blocks else None) or shift.name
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
    """Turno usado para evaluar un informe: override explícito o asignación vigente hoy."""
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
