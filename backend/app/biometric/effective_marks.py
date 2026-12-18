"""Punto único de deduplicación en lectura (asistencia, UI, diagnósticos)."""
from __future__ import annotations

from app.attendance.evaluation_models import RawMark
from app.biometric.dedup import dedupe_report_rows
from app.biometric.models import Record


def raw_mark_from_record(row: Record, *, funcionario_id=None) -> RawMark:
    return RawMark(
        record_id=row.record_id,
        device_id=row.device_id,
        user_id=row.biometric_user_id,
        funcionario_id=funcionario_id if funcionario_id is not None else row.funcionario_id_external,
        timestamp=row.timestamp,
        status=row.status_raw,
        punch=row.punch_raw,
        uid=row.uid_raw,
        source=row.source,
        source_file_name=row.source_file_name,
        import_batch_id=row.import_batch_id,
    )


def effective_marks_for_records(
    records: tuple[Record, ...] | list[Record],
    *,
    funcionario_id=None,
    activations=None,
) -> tuple[RawMark, ...]:
    marks = tuple(raw_mark_from_record(row, funcionario_id=funcionario_id) for row in records)
    return dedupe_report_rows(marks, activations=activations or {})


def effective_record_ids(
    records: tuple[Record, ...] | list[Record],
    *,
    funcionario_id=None,
    activations=None,
) -> frozenset[str]:
    return frozenset(mark.record_id for mark in effective_marks_for_records(
        records, funcionario_id=funcionario_id, activations=activations,
    ))