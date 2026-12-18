"""Agrupación de duplicados lógicos en biometric_records (lectura/saneamiento)."""
from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.attendance.models import MarkReview, RecordActivation
from app.biometric.dedup import canonical_record_preference, normalize_biometric_user_id, normalize_mark_timestamp
from app.biometric.models import EmployeeLink, Record


@dataclass
class DuplicateGroup:
    kind: str
    key: tuple
    rows: list[Record] = field(default_factory=list)

    @property
    def redundant_count(self) -> int:
        return max(0, len(self.rows) - 1)


def report_side_groups(session: Session) -> list[DuplicateGroup]:
    """Duplicados visibles en informes: mismo CI (trim) y segundo."""
    buckets: dict[tuple[str, datetime], list[Record]] = defaultdict(list)
    for row in session.scalars(select(Record).order_by(Record.timestamp, Record.record_id)):
        key = (normalize_biometric_user_id(row.biometric_user_id), normalize_mark_timestamp(row.timestamp))
        buckets[key].append(row)
    return [DuplicateGroup('report_ci_second', key, items) for key, items in buckets.items() if len(items) > 1]


def employee_groups(session: Session) -> list[DuplicateGroup]:
    buckets: dict[tuple[uuid.UUID, datetime], list[Record]] = defaultdict(list)
    for row in session.scalars(
        select(Record).where(Record.funcionario_id_external.isnot(None)).order_by(Record.timestamp, Record.record_id)
    ):
        key = (row.funcionario_id_external, normalize_mark_timestamp(row.timestamp))
        buckets[key].append(row)
    return [DuplicateGroup('employee_second', key, items) for key, items in buckets.items() if len(items) > 1]


def device_unlinked_groups(session: Session) -> list[DuplicateGroup]:
    buckets: dict[tuple[str, str, datetime], list[Record]] = defaultdict(list)
    for row in session.scalars(
        select(Record).where(Record.funcionario_id_external.is_(None)).order_by(Record.timestamp, Record.record_id)
    ):
        key = (
            row.device_id,
            normalize_biometric_user_id(row.biometric_user_id),
            normalize_mark_timestamp(row.timestamp),
        )
        buckets[key].append(row)
    return [DuplicateGroup('device_user_second', key, items) for key, items in buckets.items() if len(items) > 1]


def activation_by_record(session: Session, record_ids: Iterable[str]) -> dict[str, RecordActivation]:
    ids = tuple(record_ids)
    if not ids:
        return {}
    return {
        row.record_id: row
        for row in session.scalars(select(RecordActivation).where(RecordActivation.record_id.in_(ids)))
    }


def reviews_touching(session: Session, record_ids: Iterable[str]) -> list[tuple[MarkReview, list[str]]]:
    ids = set(record_ids)
    if not ids:
        return []
    touched = []
    for review in session.scalars(select(MarkReview)):
        decisions = review.decisions or {}
        if not isinstance(decisions, dict):
            continue
        overlap = [rid for rid in decisions if rid in ids]
        if overlap:
            touched.append((review, overlap))
    return touched


def canonical_with_dependencies(session: Session, group: DuplicateGroup) -> tuple[Record | None, str | None]:
    """Devuelve (canónico, motivo_omisión) para saneamiento seguro."""
    if len(group.rows) < 2:
        return (group.rows[0], None) if group.rows else (None, 'empty')
    ids = [row.record_id for row in group.rows]
    activations = activation_by_record(session, ids)
    reviews = reviews_touching(session, ids)
    ranked = group.rows[0]
    for candidate in group.rows[1:]:
        ranked = canonical_record_preference(ranked, candidate)
    active_states = {act.is_active for act in activations.values()}
    if len(active_states) > 1:
        return None, 'conflicting_activation_state'
    for review, overlap in reviews:
        if len(overlap) > 1:
            values = {(review.decisions or {}).get(rid) for rid in overlap}
            if len(values) > 1:
                return None, 'conflicting_mark_review'
    excluded_rows = [
        row for row in group.rows
        if (act := activations.get(row.record_id)) is not None and act.is_active is False
    ]
    if excluded_rows:
        ranked = excluded_rows[0]
        for row in excluded_rows[1:]:
            ranked = canonical_record_preference(ranked, row)
    elif activations:
        activated = [row for row in group.rows if row.record_id in activations]
        ranked = canonical_record_preference(activated[0], ranked)
        for row in activated[1:]:
            ranked = canonical_record_preference(ranked, row)
    return ranked, None


def all_duplicate_groups(session: Session) -> list[DuplicateGroup]:
    """Todos los criterios de duplicidad unificados para saneamiento seguro."""
    return merge_groups(report_side_groups(session) + employee_groups(session) + device_unlinked_groups(session))


def merge_groups(groups: list[DuplicateGroup]) -> list[DuplicateGroup]:
    """Unifica grupos que comparten record_id (misma componente conexa)."""
    parent: dict[str, str] = {}

    def find(rid: str) -> str:
        parent.setdefault(rid, rid)
        if parent[rid] != rid:
            parent[rid] = find(parent[rid])
        return parent[rid]

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for group in groups:
        ids = [row.record_id for row in group.rows]
        for rid in ids[1:]:
            union(ids[0], rid)

    by_root: dict[str, dict[str, Record]] = defaultdict(dict)
    for group in groups:
        for row in group.rows:
            by_root[find(row.record_id)][row.record_id] = row
    merged = []
    for items in by_root.values():
        if len(items) < 2:
            continue
        rows = sorted(items.values(), key=lambda row: (row.timestamp, row.record_id))
        merged.append(DuplicateGroup('merged', ('connected', rows[0].record_id), rows))
    return merged


def link_map(session: Session) -> dict[tuple[str, str], uuid.UUID]:
    return {
        (row.device_id, row.biometric_user_id.strip()): row.funcionario_id_external
        for row in session.scalars(select(EmployeeLink).where(EmployeeLink.is_active.is_(True)))
    }