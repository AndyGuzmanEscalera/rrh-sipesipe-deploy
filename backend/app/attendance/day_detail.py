"""Presentación del detalle diario: lunes a viernes transcurridos (sin sáb/dom)."""
from __future__ import annotations

from datetime import date

from app.attendance.evaluation_models import DailyEvaluation


def is_weekend(day: date) -> bool:
    return day.weekday() >= 5


def is_scheduled_workday(day: DailyEvaluation) -> bool:
    schedule = day.schedule
    return (
        schedule is not None
        and schedule.shift_id != 'nonworking'
        and bool(schedule.events)
    )


def include_day_in_detail(day: DailyEvaluation, today: date) -> bool:
    """Incluye lun–vie ya transcurridos; fines de semana solo si hay jornada planificada."""
    if day.date > today:
        return False
    if is_weekend(day.date):
        role = day.shift_role
        return bool(
            role
            and role.kind == 'shift_role'
            and is_scheduled_workday(day)
        )
    return True


def filter_detail_days(days: tuple[DailyEvaluation, ...], today: date):
    return tuple(day for day in days if include_day_in_detail(day, today))