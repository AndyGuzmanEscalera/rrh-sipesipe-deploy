"""Directorio de funcionarios con turno vigente y asignación masiva."""
from __future__ import annotations

import math
import uuid
from datetime import date
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select

from app.core.clock import local_today
from app.core.errors import problem
from app.shifts import management
from app.shifts.models import Assignment, Shift


def _employee_filters(*, page, page_size, search, is_active, unit_id, contract_type,
                      contract_unspecified, include_deleted):
    params: dict[str, Any] = {'page': page, 'page_size': page_size}
    if search:
        params['search'] = search
    if is_active is not None:
        params['is_active'] = is_active
    if is_active is None:
        params['include_deleted'] = include_deleted or True
    if unit_id:
        params['unit_id'] = str(unit_id)
    if contract_type:
        params['contract_type'] = contract_type
    if contract_unspecified:
        params['contract_type_unspecified'] = 'true'
    return params


def active_shift_snapshot(db, as_of: date | None = None) -> dict[str, dict[str, str]]:
    day = as_of or local_today()
    rows = list(db.scalars(select(Assignment).where(
        Assignment.valid_from <= day,
        or_(Assignment.valid_to.is_(None), Assignment.valid_to >= day),
    )))
    by_employee: dict[str, list[Assignment]] = {}
    for row in rows:
        by_employee.setdefault(str(row.funcionario_id_external), []).append(row)
    shift_ids = {row.shift_id for items in by_employee.values() for row in items}
    names = {row.id: row.name for row in db.scalars(select(Shift).where(Shift.id.in_(shift_ids)))}
    snapshot: dict[str, dict[str, str]] = {}
    for employee_id, items in by_employee.items():
        if len(items) != 1:
            continue
        row = items[0]
        snapshot[employee_id] = {
            'shift_id': str(row.shift_id),
            'shift_name': names.get(row.shift_id, 'Turno'),
        }
    return snapshot


def _enrich_employee(row: dict, snapshot: dict[str, dict[str, str]]) -> dict:
    data = dict(row)
    assigned = snapshot.get(str(data.get('id')))
    if assigned:
        data['assigned_shift_id'] = assigned['shift_id']
        data['assigned_shift_name'] = assigned['shift_name']
    else:
        data['assigned_shift_id'] = None
        data['assigned_shift_name'] = None
    return data


def _matches_shift(employee_id: str, shift_filter: str | None, snapshot: dict) -> bool:
    if not shift_filter or shift_filter == 'all':
        return True
    assigned = snapshot.get(str(employee_id))
    if shift_filter == 'none':
        return assigned is None
    return assigned is not None and assigned.get('shift_id') == shift_filter


def list_employees_directory(
    client,
    db,
    *,
    page: int,
    page_size: int,
    search: str | None,
    is_active: bool | None,
    unit_id: uuid.UUID | None,
    contract_type: str | None,
    contract_unspecified: bool,
    shift_filter: str | None,
    as_of: date | None,
):
    if page < 1 or page_size < 1 or page_size > 200:
        raise problem('invalid_pagination', 'Página o tamaño inválido.', 422)
    snapshot = active_shift_snapshot(db, as_of)
    base_filters = dict(
        search=search,
        is_active=is_active,
        unit_id=unit_id,
        contract_type=contract_type,
        contract_unspecified=contract_unspecified,
        include_deleted=is_active is None,
    )
    if page_size <= 100 and (not shift_filter or shift_filter == 'all'):
        payload = client.request(
            'admin/employees',
            _employee_filters(page=page, page_size=page_size, **base_filters),
        )
        items = [_enrich_employee(row, snapshot) for row in payload.get('items', [])]
        return dict(
            page=int(payload.get('page', page)),
            page_size=int(payload.get('page_size', page_size)),
            total=int(payload.get('total', len(items))),
            total_pages=int(payload.get('total_pages', 1)),
            items=items,
            snapshot_date=(as_of or local_today()).isoformat(),
        )

    matched: list[dict] = []
    current_page = 1
    total_pages = 1
    while current_page <= total_pages:
        payload = client.request(
            'admin/employees',
            _employee_filters(page=current_page, page_size=100, **base_filters),
        )
        total_pages = max(int(payload.get('total_pages', 1)), total_pages)
        for row in payload.get('items', []):
            if _matches_shift(row.get('id'), shift_filter, snapshot):
                matched.append(_enrich_employee(row, snapshot))
        current_page += 1

    start = (page - 1) * page_size
    end = start + page_size
    page_items = matched[start:end]
    total = len(matched)
    return dict(
        page=page,
        page_size=page_size,
        total=total,
        total_pages=max(1, math.ceil(total / page_size)) if total else 1,
        items=page_items,
        snapshot_date=(as_of or local_today()).isoformat(),
    )


class BulkAssignmentInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    employee_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    shift_id: uuid.UUID | None = None
    effective_from: date | None = None
    acknowledge_historical_vigence: bool = False


def bulk_change_assignments(db, client, payload: BulkAssignmentInput, actor_id: uuid.UUID):
    management.lock_shift_writes(db)
    succeeded: list[str] = []
    failed: list[dict[str, str]] = []
    for employee_id in payload.employee_ids:
        try:
            client.get_employee(employee_id)
            change = management.ChangeAssignment(
                shift_id=payload.shift_id,
                effective_from=payload.effective_from,
                acknowledge_historical_vigence=payload.acknowledge_historical_vigence,
            )
            management.change_assignment(db, employee_id, change, actor_id)
            succeeded.append(str(employee_id))
        except HTTPException as exc:
            detail = exc.detail
            if isinstance(detail, dict) and detail.get('message'):
                text = detail['message']
            elif isinstance(detail, str) and detail:
                text = detail
            else:
                text = 'No se pudo asignar el turno.'
            failed.append({'employee_id': str(employee_id), 'message': text})
    effective = payload.effective_from
    if effective is None:
        effective = local_today()
    return {
        'effective_from': effective.isoformat(),
        'shift_id': str(payload.shift_id) if payload.shift_id else None,
        'succeeded': succeeded,
        'failed': failed,
        'summary': {
            'total': len(payload.employee_ids),
            'succeeded': len(succeeded),
            'failed': len(failed),
        },
    }