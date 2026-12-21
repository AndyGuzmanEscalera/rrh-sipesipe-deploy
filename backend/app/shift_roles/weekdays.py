"""Máscaras de días laborables (bit 0 = lunes … bit 6 = domingo)."""
from __future__ import annotations

from datetime import date

WEEKDAY_MASKS = tuple(1 << index for index in range(7))


def weekday_bit(day: date) -> int:
    return WEEKDAY_MASKS[day.weekday()]


def is_working_day(day: date, working_mask: int, rest_mask: int) -> bool:
    bit = weekday_bit(day)
    if rest_mask & bit:
        return False
    if working_mask & bit:
        return True
    return False