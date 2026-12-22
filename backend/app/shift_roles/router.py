import uuid
from datetime import date

from fastapi import APIRouter, Depends

from app.core.security import require_permission
from app.db.session import get_db
from app.shift_roles import service
from app.shift_roles.schemas import (
    DuplicateShiftRoleInput,
    ShiftRoleAmendInput,
    ShiftRoleSaveInput,
    ShiftRoleValidateResult,
)

router = APIRouter(prefix='/rrhh/shift-roles', tags=['shift-roles'])


@router.get('')
def list_shift_roles(
    status: str | None = None,
    organizational_unit_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.read')),
):
    return service.list_campaigns(
        db,
        status=status,
        unit_id=organizational_unit_id,
        date_from=date_from,
        date_to=date_to,
    )


@router.get('/{campaign_id}')
def get_shift_role(campaign_id: uuid.UUID, db=Depends(get_db), actor=Depends(require_permission('rrhh.read'))):
    return service.campaign_detail(db, campaign_id)


@router.post('', status_code=201)
def create_shift_role(
    payload: ShiftRoleSaveInput,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.manage')),
):
    return service.save_campaign(db, payload, actor.id)


@router.put('/{campaign_id}')
def update_shift_role(
    campaign_id: uuid.UUID,
    payload: ShiftRoleSaveInput,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.manage')),
):
    return service.save_campaign(db, payload, actor.id, campaign_id)


@router.post('/{campaign_id}/amend')
def amend_shift_role(
    campaign_id: uuid.UUID,
    payload: ShiftRoleAmendInput,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.manage')),
):
    return service.amend_published_campaign(db, campaign_id, payload, actor.id)


@router.post('/{campaign_id}/publish')
def publish_shift_role(
    campaign_id: uuid.UUID,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.manage')),
):
    return service.publish_campaign(db, campaign_id, actor.id)


@router.post('/{campaign_id}/cancel')
def cancel_shift_role(
    campaign_id: uuid.UUID,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.manage')),
):
    return service.cancel_campaign(db, campaign_id, actor.id)


@router.post('/{campaign_id}/duplicate', status_code=201)
def duplicate_shift_role(
    campaign_id: uuid.UUID,
    payload: DuplicateShiftRoleInput | None = None,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.manage')),
):
    return service.duplicate_campaign(db, campaign_id, actor.id, options=payload)


@router.post('/{campaign_id}/validate', response_model=ShiftRoleValidateResult)
def validate_shift_role(
    campaign_id: uuid.UUID,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.read')),
):
    row = service.get_campaign(db, campaign_id)
    return service.validation_report(db, row)


@router.get('/{campaign_id}/preview')
def preview_shift_role(
    campaign_id: uuid.UUID,
    db=Depends(get_db),
    actor=Depends(require_permission('rrhh.read')),
):
    return service.preview_campaign(db, campaign_id)