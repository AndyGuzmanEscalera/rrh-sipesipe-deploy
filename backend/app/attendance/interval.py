"""Jornada de varios días: una sola jornada laboral evaluada por intervalo.

La jornada empieza en una fecha y hora y termina en otra fecha y hora, incluso
al día siguiente. Se evalúa como un único bloque de trabajo: no se divide en
jornadas diarias ni se recalcula por día. Los horarios institucionales no la
parten en silencio: si existe una jornada institucional activa dentro del
intervalo, el conflicto se informa y la jornada se mantiene íntegra.
"""
from datetime import date, datetime, time, timedelta

from app.core.errors import problem
from app.attendance.evaluation import evaluate_day, period_summary, calendar_days
from app.attendance.evaluation_models import (DaySchedule, EvaluationParameters,
                                              EvaluationPeriod, EventKind,
                                              ExpectedEvent, IndividualReport,
                                              ShiftHeader)
from app.attendance.repository import employee_header
from app.attendance import special_schedules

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


def interval_dates(start, end):
    days = (end.date() - start.date()).days
    return [start.date() + timedelta(days=index) for index in range(days + 1)]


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


def report_interval(service, employee_id, start, end, tolerances):
    """Informe individual de una jornada de varios días."""
    if end <= start:
        raise problem('invalid_report_interval',
                      'La hora de fin debe ser posterior a la de inicio.', 422)
    if end - start > timedelta(days=MAX_INTERVAL_DAYS):
        raise problem('invalid_report_interval',
                      f'La jornada de varios días no puede superar {MAX_INTERVAL_DAYS} días.', 422)
    employee = service.client.get_employee(employee_id)
    header = employee_header(employee)
    document = service._document_number(employee)
    start_tolerance, end_tolerance = tolerances
    values = EvaluationParameters(
        morning_entry_tolerance=start_tolerance * 60, morning_exit_tolerance=0,
        afternoon_entry_tolerance=0, afternoon_exit_tolerance=end_tolerance * 60,
        minimum_return_interval=0, duplicate_window=0)
    marks = service.repository.records_in_interval(employee_id, start, end, document)
    marks, excluded = service._apply_activation_states(marks)
    dates = interval_dates(start, end)
    specials = special_schedules.active_by_date(service.db, dates)
    conflicts = tuple(specials.values())
    devices, complete = service.repository.report_coverage(
        employee_id, start.date(), end.date(), document)
    covered = bool(devices) and end.date() < service.today_fn() and devices <= complete.get(end.date(), set())
    day = evaluate_interval(employee_id, start, end, marks, values, coverage=covered,
                            now=service.now_fn(), conflicts=conflicts)
    all_marks = service.repository.records_in_interval(employee_id, start, end, document)
    day = day.model_copy(update={'original_records': all_marks,
                                 'excluded_record_ids': tuple(mark.record_id for mark in excluded)})
    period = EvaluationPeriod(start_date=start.date(), end_exclusive=end.date() + timedelta(days=1))
    pending = tuple(day.pending_configuration)
    return IndividualReport(
        ready=not pending, single_shift=True, employee=header, period=period,
        period_confirmed=True, configured_shift_names=(),
        shifts=(ShiftHeader(id='multi-day-report', name='Jornada de varios días'),),
        biometric_coverage='confirmed' if covered else 'unknown',
        pending_configuration=pending, days=(day,), calendar=calendar_days((day,)),
        summary=period_summary((day,)))
