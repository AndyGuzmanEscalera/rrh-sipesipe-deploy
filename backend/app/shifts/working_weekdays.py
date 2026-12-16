"""Días de la semana con obligación de asistencia según turno (ISO 1=lunes … 7=domingo)."""
from __future__ import annotations

from datetime import date

from app.shifts.models import CalendarDay, Shift


def parse_working_weekdays(shift: Shift | None) -> frozenset[int]:
    if shift is None:
        return frozenset()
    raw = (shift.windows or {}).get('working_weekdays')
    if raw is None:
        return frozenset()
    return frozenset(int(day) for day in raw if 1 <= int(day) <= 7)


def persist_working_weekdays(windows: dict, weekdays: list[int]) -> dict:
    unique = sorted({int(day) for day in weekdays if 1 <= int(day) <= 7})
    if not unique:
        raise ValueError('working_weekdays must include at least one weekday')
    merged = dict(windows or {})
    merged['working_weekdays'] = unique
    return merged


def shift_applies_on_date(
    shift: Shift,
    day: date,
    calendar_entry: CalendarDay | None,
) -> bool:
    """Calendario por funcionario prevalece; sin fila, aplica el patrón del turno."""
    if calendar_entry is not None:
        return calendar_entry.is_working
    pattern = parse_working_weekdays(shift)
    if not pattern:
        return False
    return day.isoweekday() in pattern