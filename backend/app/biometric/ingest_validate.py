"""Validación de filas de ingestión biométrica (TXT y API)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.attendance.schemas import NormalizedRecord
from app.biometric.timestamp_parse import TimestampParseError, parse_device_timestamp


@dataclass(frozen=True)
class IngestRejection:
    line_number: int | None
    reason: str
    raw_line: str | None = None
    user_id: str | None = None


def _rejection_from_raw(raw: Any, reason: str) -> IngestRejection:
    if not isinstance(raw, dict):
        return IngestRejection(line_number=None, reason=reason, raw_line=str(raw)[:500])
    return IngestRejection(
        line_number=raw.get('line_number') if isinstance(raw.get('line_number'), int) else None,
        reason=reason,
        raw_line=str(raw.get('raw_line'))[:2000] if raw.get('raw_line') is not None else None,
        user_id=str(raw.get('user_id')).strip()[:100] if raw.get('user_id') is not None else None,
    )


def normalize_record_payload(raw: dict, device_id: str) -> tuple[NormalizedRecord, dict]:
    if not isinstance(raw, dict) or raw.get('device_id', device_id) != device_id:
        raise ValueError('Registro no válido o dispositivo inconsistente.')
    fields = {key: raw.get(key) for key in NormalizedRecord.model_fields}
    try:
        parsed = parse_device_timestamp(fields['timestamp'])
    except TimestampParseError as exc:
        raise ValueError(str(exc)) from exc
    fields['timestamp'] = parsed.value
    value = NormalizedRecord.model_validate(fields)
    if not value.user_id.strip():
        raise ValueError('Identificador biométrico vacío.')
    enriched = dict(raw)
    enriched['timestamp'] = parsed.canonical
    return value, enriched