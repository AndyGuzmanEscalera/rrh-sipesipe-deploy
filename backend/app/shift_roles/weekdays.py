"""Máscaras de días laborables (bit 0 = lunes … bit 6 = domingo)."""
from __future__ import annotations

from datetime import date

WEEKDAY_MASKS = tuple(1 << index for index in range(7))


def weekday_bit(day: date) -> int:
    return WEEKDAY_MASKS[day.weekday()]


def is_working_day(day: date, working_mask: int, rest_mask: int) -> bool:
    return plan_kind(day, working_mask, rest_mask) == 'work'


def plan_kind(day: date, working_mask: int, rest_mask: int) -> str:
    """work | rest | unplanned (sin overlay de rol; no es descanso explícito)."""
    bit = weekday_bit(day)
    if rest_mask & bit:
        return 'rest'
    if working_mask & bit:
        return 'work'
    return 'unplanned'