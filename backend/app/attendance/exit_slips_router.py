"""Listado global y mantenimiento de papeletas de salida."""
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.attendance.exit_authorizations import (
    list_exit_authorizations_admin,
    parse_local_moment,
    save_exit_authorization_admin,
    void_exit_authorization_admin,
)
from app.core.security import make_client, require_permission
from app.db.session import get_db

router = APIRouter(tags=['attendance'])


class ExitAuthorizationAdminInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    id: uuid.UUID | None = None
    employee_id: uuid.UUID
    authorized_from: str
    authorized_to: str
    reason_code: str = Field(min_length=1, max_length=64)
    modality: Literal['hours', 'days'] = 'hours'
    detail: str | None = Field(default=None, max_length=500)
    sheet_number: str | None = Field(default=None, max_length=100)


@router.get('/rrhh/attendance/exit-authorizations')
def list_exit_authorizations_route(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=50, ge=1, le=200),
        search: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        reason_code: str | None = None,
        contract_type: str | None = None,
        is_active: bool | None = None,
        include_voided: bool = Query(default=False),
        db=Depends(get_db),
        client=Depends(make_client),
        actor=Depends(require_permission('rrhh.read'))):
    return list_exit_authorizations_admin(
        db, client, page=page, page_size=page_size, search=search,
        date_from=date_from, date_to=date_to, reason_code=reason_code,
        contract_type=contract_type, is_active=is_active, include_voided=include_voided)


@router.put('/rrhh/attendance/exit-authorizations')
def save_exit_authorization_route(payload: ExitAuthorizationAdminInput,
                                  db=Depends(get_db),
                                  client=Depends(make_client),
                                  actor=Depends(require_permission('rrhh.manage'))):
    start = parse_local_moment(payload.authorized_from, 'inicial')
    end = parse_local_moment(payload.authorized_to, 'final')
    anchor = start.date()
    return save_exit_authorization_admin(
        db, client, payload.employee_id, anchor, start, end,
        payload.reason_code, payload.modality, payload.detail,
        payload.sheet_number, actor.id, authorization_id=payload.id)


@router.delete('/rrhh/attendance/exit-authorizations/{authorization_id}')
def void_exit_authorization_route(authorization_id: uuid.UUID,
                                  db=Depends(get_db),
                                  actor=Depends(require_permission('rrhh.manage'))):
    return void_exit_authorization_admin(db, authorization_id, actor.id)