"""Identidad lógica de marcaciones biométricas (deduplicación global)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.biometric.models import Record

LINKED_INDEX = 'uq_biometric_records_employee_second'
UNLINKED_INDEX = 'uq_biometric_records_device_user_second'


def normalize_mark_timestamp(value: datetime) -> datetime:
    """Hora local sin microsegundos (granularidad: segundo)."""
    if value.tzinfo is not None:
        raise ValueError('Marcación con zona horaria no soportada')
    return value.replace(microsecond=0)


def normalize_biometric_user_id(user_id: str) -> str:
    return (user_id or '').strip()


def linked_logical_key(funcionario_id: uuid.UUID, timestamp: datetime) -> tuple[uuid.UUID, datetime]:
    return funcionario_id, normalize_mark_timestamp(timestamp)


def unlinked_logical_key(device_id: str, user_id: str, timestamp: datetime) -> tuple[str, str, datetime]:
    return device_id, normalize_biometric_user_id(user_id), normalize_mark_timestamp(timestamp)


def report_logical_key(biometric_user_id: str, timestamp: datetime) -> tuple[str, datetime]:
    """Criterio de lectura por CI (informes de asistencia)."""
    return normalize_biometric_user_id(biometric_user_id), normalize_mark_timestamp(timestamp)


def canonical_record_preference(left: Record, right: Record) -> Record:
    """Elige la fila canónica entre dos duplicados lógicos."""

    def score(row: Record) -> tuple:
        source_rank = 1 if row.source == 'SOURCE_API' else 0
        linked = 1 if row.funcionario_id_external is not None else 0
        synced = row.synced_at or row.created_at
        return (source_rank, linked, synced, row.record_id)

    return left if score(left) >= score(right) else right


def dedupe_report_rows(rows: tuple, *, preserved_record_ids: frozenset[str] | None = None) -> tuple:
    """Una marcación por segundo y CI, sin ocultar decisiones manuales (activaciones).

    Las marcas con fila en ``attendance_record_activations`` se conservan todas aunque
    compartan segundo; solo se colapsan duplicados sin decisión registrada.
    """
    from collections import defaultdict

    preserved_record_ids = preserved_record_ids or frozenset()

    def score(mark) -> tuple:
        source_rank = 1 if getattr(mark, 'source', None) == 'SOURCE_API' else 0
        linked = 1 if getattr(mark, 'funcionario_id', None) is not None else 0
        return (source_rank, linked, mark.record_id)

    buckets: dict[tuple[str, datetime], list] = defaultdict(list)
    for row in rows:
        buckets[report_logical_key(row.user_id, row.timestamp)].append(row)
    merged: list = []
    for group in buckets.values():
        preserved = [row for row in group if row.record_id in preserved_record_ids]
        remainder = [row for row in group if row.record_id not in preserved_record_ids]
        merged.extend(preserved)
        if remainder:
            best = remainder[0]
            for candidate in remainder[1:]:
                if score(candidate) > score(best):
                    best = candidate
            merged.append(best)
    return tuple(sorted(merged, key=lambda item: (item.timestamp, item.record_id)))