"""Jornada de varios días: una sola jornada laboral evaluada por intervalo.

Las horas de inicio y fin se obtienen del calendario institucional o de los
turnos vigentes en las fechas de los extremos. Se evalúa un único bloque.
Una jornada institucional activa en una fecha interior se informa como conflicto.
"""
from datetime import date, datetime, time, timedelta

from app.core.errors import problem
from app.attendance.evaluation import evaluate_day, period_summary, calendar_days
from app.attendance.evaluation_models import (DaySchedule,
                                              EvaluationPeriod, EventKind,
                                              ExpectedEvent, IndividualReport,
                                              ShiftHeader)
from app.attendance.repository import employee_header
from app.attendance import special_schedules
from app.shifts.repository import effective_parameters

MAX_INTERVAL_DAYS = 31


def parse_moment(value, field):
    """Interpreta una fecha y hora 'YYYY-MM-DDTHH:MM' en hora local."""
    text = (value or '').strip()
    if not text:
        raise problem('invalid_report_interval',
                      'Indique la fecha y hora de inicio y de fin de la jornada.', 422)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise problem('invalid_report_interval',
                      f'La fecha y hora de {field} no es válida (use AAAA-MM-DDTHH:MM).', 422)
    if moment.tzinfo is not None:
        raise problem('invalid_report_interval',
                      f'La fecha y hora de {field} se indica en hora local, sin zona.', 422)
    return moment.replace(second=0, microsecond=0)


def build_interval_schedule(start, end):
    """Jornada de un solo bloque: entrada al inicio y salida al final."""
    events = (
        ExpectedEvent(kind=EventKind.MORNING_ENTRY, expected_at=start,
                      window_start=start - timedelta(hours=4), window_end=start + timedelta(hours=4)),
        ExpectedEvent(kind=EventKind.FINAL_EXIT, expected_at=end,
                      window_start=end - timedelta(hours=4), window_end=end + timedelta(hours=4)),
    )
    return DaySchedule(day=start.date(), shift_id='multi-day-report',
                       name='Jornada de varios días', events=events, cross_day=True)


def evaluate_interval(employee_id, start, end, marks, parameters, coverage=None, now=None,
                       conflicts=()):
    """Evalúa la jornada de varios días como un único bloque de trabajo."""
    schedule = build_interval_schedule(start, end)
    day = evaluate_day(employee_id, start.date(), schedule, parameters, marks,
                       coverage=coverage, now=now, allow_span=True)
    pending = tuple(day.pending_configuration)
    if conflicts:
        pending = tuple(dict.fromkeys((*pending, 'special_schedule_conflict')))
    return day.model_copy(update={'pending_configuration': pending})


def report_interval(service, employee_id, start_date, end_date):
    """Evaluate a cross-day block using the institutional schedules at its boundaries."""
    if not start_date < end_date < date.max or (end_date - start_date).days > MAX_INTERVAL_DAYS:
        raise problem('invalid_report_interval', 'Seleccione fechas distintas para un intervalo de hasta 31 días.', 422)
    dates = [start_date + timedelta(days=index) for index in range((end_date - start_date).days + 1)]
    schedules, configured_shifts = service.shifts.evaluation_report_schedules(
        employee_id, dates)
    first, _ = schedules[start_date]
    last, _ = schedules[end_date]
    from app.attendance.service import _schedule_shift_uuid
    specials = special_schedules.active_by_date(
        service.db, dates, shift_ids_by_date={
            start_date: _schedule_shift_uuid(first),
            end_date: _schedule_shift_uuid(last),
        })
    first_special = specials.get(start_date)
    if first_special is not None:
        first = special_schedules.build_day_schedule(first_special, start_date)
    if end_date in specials:
        last = special_schedules.build_day_schedule(specials[end_date], end_date)
    if not first or not first.events or not last or not last.events:
        return service.report_range(employee_id, start_date, end_date)
    start, end = first.events[0].expected_at, last.events[-1].expected_at
    parameters, _ = service.repository.parameters_on(start_date)
    values = (special_schedules.evaluation_parameters(first_special, parameters)
              if first_special is not None else effective_parameters(first, parameters))
    if values is None:
        return service.report_range(employee_id, start_date, end_date)
    values = values.model_copy(update={'morning_entry_tolerance': values.tolerance(first.events[0].kind)})
    employee = service.client.get_employee(employee_id)
    header = employee_header(employee)
    document = service._document_number(employee)
    all_marks = service.repository.records_in_interval(
        employee_id, max(datetime.combine(start_date, time.min), start - timedelta(hours=4)),
        min(datetime.combine(end_date, time(23, 59, 59)), end + timedelta(hours=4)), document)
    marks, excluded = service._apply_activation_states(all_marks)
    conflicts = tuple(special for day, special in specials.items() if start_date < day < end_date)
    devices, complete = service.repository.report_coverage(
        employee_id, start.date(), end.date(), document)
    covered = bool(devices) and end.date() < service.today_fn() and devices <= complete.get(end.date(), set())
    day = evaluate_interval(employee_id, start, end, marks, values, coverage=covered,
                            now=service.now_fn(), conflicts=conflicts)
    day = day.model_copy(update={'original_records': all_marks, 'parameters_snapshot': values,
                                 'excluded_record_ids': tuple(mark.record_id for mark in excluded)})
    period = EvaluationPeriod(start_date=start.date(), end_exclusive=end.date() + timedelta(days=1))
    pending = tuple(day.pending_configuration)
    return IndividualReport(
        ready=not pending, single_shift=True, employee=header, period=period,
        period_confirmed=True, configured_shift_names=configured_shifts,
        shifts=(ShiftHeader(id='multi-day-report', name='Jornada de varios días'),),
        biometric_coverage='confirmed' if covered else 'unknown',
        pending_configuration=pending, days=(day,), calendar=calendar_days((day,)),
        summary=period_summary((day,)))
