"""Cierre de jornada para cobertura y evaluación (America/La_Paz vía now/today inyectados)."""
from __future__ import annotations

from datetime import date, datetime

from app.attendance.evaluation_models import DaySchedule


def evaluation_day_closed(
    day: date,
    schedule: DaySchedule | None,
    today: date,
    now: datetime,
) -> bool:
    """True cuando la jornada del día ya terminó y puede confirmarse cobertura."""
    if day > today:
        return False
    if schedule is None or not schedule.events:
        return day < today
    if now >= schedule.events[-1].window_end:
        return True
    return day < today


def period_includes_future_days(end: date, today: date) -> bool:
    return end > today