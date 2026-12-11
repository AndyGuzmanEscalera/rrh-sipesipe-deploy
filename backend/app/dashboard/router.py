from calendar import monthrange
from datetime import date

from fastapi import APIRouter, Depends

from app.core.clock import local_today
from app.core.security import make_client, require_permission
from app.dashboard.service import build_overview
from app.db.session import get_db

router = APIRouter(tags=['dashboard'])


@router.get('/rrhh/dashboard/overview')
def dashboard_overview(date_from: date, date_to: date, db=Depends(get_db),
                       client=Depends(make_client),
                       actor=Depends(require_permission('rrhh.read'))):
    today = local_today()
    return build_overview(
        db, client, today.replace(day=1),
        today.replace(day=monthrange(today.year, today.month)[1]),
        actor_id=actor.id,
    )
