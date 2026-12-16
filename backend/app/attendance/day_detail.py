"""Visibilidad del detalle diario: jornadas laborables transcurridas y días con evidencia."""
from __future__ import annotations

from datetime import date

from app.attendance.evaluation_models import DailyEvaluation


def is_scheduled_workday(day: DailyEvaluation) -> bool:
    schedule = day.schedule
    return (
        schedule is not None
        and schedule.shift_id != 'nonworking'
        and bool(schedule.events)
    )


def include_day_in_detail(day: DailyEvaluation, today: date) -> bool:
    """Incluye jornadas laborables ya transcurridas y días con marcaciones reales."""
    if day.date > today:
        return False
    if day.original_records:
        return True
    return is_scheduled_workday(day)


def filter_detail_days(days: tuple[DailyEvaluation, ...], today: date):
    return tuple(day for day in days if include_day_in_detail(day, today))