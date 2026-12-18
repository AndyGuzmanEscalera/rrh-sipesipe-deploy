"""Marcaciones redundantes en el motor (mismo CI + segundo), distintas del RAW."""
from __future__ import annotations

from datetime import datetime

from app.attendance.evaluation_models import RawMark


def logical_second_key(mark: RawMark) -> tuple[str, datetime]:
    return (mark.user_id.strip(), mark.timestamp.replace(microsecond=0))


def is_logical_second_duplicate(left: RawMark, right: RawMark) -> bool:
    return logical_second_key(left) == logical_second_key(right)


def drop_same_second_as_selected(
    additional: list[RawMark],
    selected: list[RawMark],
) -> list[RawMark]:
    """Excluye duplicados lógicos ya representados por una marca principal."""
    selected_keys = {logical_second_key(mark) for mark in selected}
    return [mark for mark in additional if logical_second_key(mark) not in selected_keys]


def unit_is_same_second_cluster(unit: tuple[RawMark, ...] | list[RawMark]) -> bool:
    if len(unit) <= 1:
        return False
    return len({logical_second_key(mark) for mark in unit}) == 1