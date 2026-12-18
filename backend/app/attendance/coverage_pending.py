"""Cuándo mostrar pendiente de cobertura biométrica vs falta real de marcas."""
from __future__ import annotations

from app.attendance.evaluation_models import DailyEvaluation, DayStatus


def biometric_coverage_pending(
    *,
    coverage_flag: bool | None,
    devices: set[str] | frozenset[str],
    closed: bool,
    result: DailyEvaluation,
    has_marks: bool,
) -> bool:
    """True solo si la sincronización del dispositivo está incompleta y no hay evidencia útil."""
    if coverage_flag is not False or not devices or not closed:
        return False
    if result.status == DayStatus.IN_PROGRESS:
        return False
    if result.events and all(item.association == "ASSIGNED" for item in result.events):
        return False
    if has_marks and result.status is not DayStatus.NO_DATA:
        return False
    if result.reason == "no_records_not_proof_of_absence" and has_marks:
        return False
    return not has_marks