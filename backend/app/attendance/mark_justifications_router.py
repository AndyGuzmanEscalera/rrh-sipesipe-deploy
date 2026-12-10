"""Rutas de mantenimiento de justificativos de marcación."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query

from app.attendance import mark_justifications as service
from app.attendance.mark_justifications import MarkJustificationInput
from app.core.security import make_client, require_permission
from app.db.session import get_db

router = APIRouter(tags=['attendance'])


@router.get('/rrhh/attendance/mark-justifications')
def list_mark_justifications_route(date_from: date | None = None, date_to: date | None = None,
                                   active: bool | None = None,
                                   page: int = Query(default=1, ge=1),
                                   page_size: int = Query(default=50, ge=1, le=200),
                                   db=Depends(get_db),
                                   actor=Depends(require_permission('rrhh.read'))):
    return service.list_mark_justifications(
        db, date_from=date_from, date_to=date_to, active=active, page=page, page_size=page_size)


@router.get('/rrhh/attendance/mark-justifications/{justification_id}')
def get_mark_justification_route(justification_id: uuid.UUID, db=Depends(get_db),
                                 actor=Depends(require_permission('rrhh.read'))):
    return service.get_mark_justification(db, justification_id)


@router.post('/rrhh/attendance/mark-justifications', status_code=201)
def create_mark_justification_route(payload: MarkJustificationInput, db=Depends(get_db),
                                    client=Depends(make_client),
                                    actor=Depends(require_permission('rrhh.manage'))):
    return service.create_mark_justification(db, client, payload, actor.id)


@router.put('/rrhh/attendance/mark-justifications/{justification_id}')
def update_mark_justification_route(justification_id: uuid.UUID, payload: MarkJustificationInput,
                                    db=Depends(get_db), client=Depends(make_client),
                                    actor=Depends(require_permission('rrhh.manage'))):
    return service.update_mark_justification(db, client, justification_id, payload, actor.id)


@router.delete('/rrhh/attendance/mark-justifications/{justification_id}')
def void_mark_justification_route(justification_id: uuid.UUID, db=Depends(get_db),
                                  actor=Depends(require_permission('rrhh.manage'))):
    return service.void_mark_justification(db, justification_id, actor.id)


@router.get('/rrhh/attendance/mark-justifications/{justification_id}/history')
def mark_justification_history(justification_id: uuid.UUID, db=Depends(get_db),
                               actor=Depends(require_permission('rrhh.read'))):
    from sqlalchemy import select
    from app.attendance.models import MarkJustificationAudit

    service.get_mark_justification(db, justification_id)
    rows = db.scalars(select(MarkJustificationAudit).where(
        MarkJustificationAudit.justification_id == justification_id,
    ).order_by(MarkJustificationAudit.created_at.desc()))
    return [{'id': str(row.id), 'action': row.action,
             'actor_user_id_external': str(row.actor_user_id_external)
             if row.actor_user_id_external else None,
             'detail': row.detail,
             'created_at': row.created_at.isoformat() if row.created_at else None} for row in rows]