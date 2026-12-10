from datetime import date

from fastapi import APIRouter, Depends

from app.core.security import make_client, require_permission
from app.dashboard.service import build_overview
from app.db.session import get_db

router = APIRouter(tags=['dashboard'])


@router.get('/rrhh/dashboard/overview')
def dashboard_overview(date_from: date, date_to: date, db=Depends(get_db),
                       client=Depends(make_client),
                       actor=Depends(require_permission('rrhh.read'))):
    return build_overview(db, client, date_from, date_to)