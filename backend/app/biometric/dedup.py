"""Identidad lógica de marcaciones biométricas (deduplicación global, sin DELETE)."""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import TYPE_CHECKING, Mapping, Protocol

if TYPE_CHECKING:
    from app.biometric.models import Record


class _ActivationView(Protocol):
    is_active: bool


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
    """Criterio único de lectura/cálculo por CI (informes de asistencia)."""
    return normalize_biometric_user_id(biometric_user_id), normalize_mark_timestamp(timestamp)


def ci_second_ingest_key(biometric_user_id: str, timestamp: datetime) -> tuple[str, datetime]:
    """Clave de ingestión: misma persona (CI) + mismo segundo = una marcación lógica."""
    return report_logical_key(biometric_user_id, timestamp)


def canonical_record_preference(left: Record, right: Record) -> Record:
    """Elige la fila canónica entre dos duplicados lógicos."""

    def score(row: Record) -> tuple:
        source_rank = 1 if row.source == 'SOURCE_API' else 0
        linked = 1 if row.funcionario_id_external is not None else 0
        synced = row.synced_at or row.created_at
        return (source_rank, linked, synced, row.record_id)

    return left if score(left) >= score(right) else right


def _mark_score(mark) -> tuple:
    source_rank = 1 if getattr(mark, 'source', None) == 'SOURCE_API' else 0
    linked = 1 if getattr(mark, 'funcionario_id', None) is not None else 0
    synced = getattr(mark, 'synced_at', None) or getattr(mark, 'created_at', None)
    return (source_rank, linked, synced or datetime.min, mark.record_id)


def dedupe_report_rows(
    rows: tuple,
    *,
    activations: Mapping[str, _ActivationView] | None = None,
) -> tuple:
    """Una marcación efectiva por CI y segundo para cálculo; conserva exclusiones manuales.

    - Marcas **desactivadas** (``is_active is False``) se conservan todas para el detalle.
    - Entre el resto, solo **una** marca por segundo y CI entra al cálculo (incluso si
      hubiera varias con activación explícita activa).
    - No reactiva una exclusión manual mediante otra fila duplicada del mismo segundo.
    """
    activations = activations or {}

    def excluded_from_evaluation(mark) -> bool:
        decision = activations.get(mark.record_id)
        return decision is not None and decision.is_active is False

    buckets: dict[tuple[str, datetime], list] = defaultdict(list)
    for row in rows:
        buckets[report_logical_key(row.user_id, row.timestamp)].append(row)
    merged: list = []
    for group in buckets.values():
        excluded = [row for row in group if excluded_from_evaluation(row)]
        eval_candidates = [row for row in group if not excluded_from_evaluation(row)]
        merged.extend(excluded)
        if eval_candidates:
            best = eval_candidates[0]
            for candidate in eval_candidates[1:]:
                if _mark_score(candidate) > _mark_score(best):
                    best = candidate
            merged.append(best)
    return tuple(sorted(merged, key=lambda item: (item.timestamp, item.record_id)))