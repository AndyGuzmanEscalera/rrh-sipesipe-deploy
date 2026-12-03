import uuid
from datetime import date
from fastapi import APIRouter,Depends,Query
from app.core.security import require_permission,make_client
from app.db.session import get_db
from app.core.errors import problem
from app.reports.service import ReportService
from app.attendance.evaluation_models import IndividualReport
from app.attendance.interval import parse_moment,report_interval

router=APIRouter(tags=['reports'])


@router.get('/rrhh/attendance/employees/{employee_id}/report',response_model=IndividualReport)
def report(employee_id: uuid.UUID, contract_type_id: uuid.UUID | None = None,
           year: int | None = Query(default=None, ge=1901, le=9998),
           month: int | None = Query(default=None, ge=1, le=12),
           start_date: date | None = None, end_date: date | None = None,
           date_from: date | None = None, date_to: date | None = None,
           shift_id: uuid.UUID | None = None,
           interval_start: str | None = None, interval_end: str | None = None,
           db=Depends(get_db), actor=Depends(require_permission('rrhh.read')), client=Depends(make_client)):
    service = ReportService(db, client)
    if interval_start is not None or interval_end is not None:
        # Jornada de varios días: un único bloque de trabajo evaluado por
        # intervalo, que puede cruzar la medianoche.
        if any(value is not None for value in (contract_type_id, year, month, start_date, end_date,
                                                date_from, date_to, shift_id)):
            raise problem('invalid_report_range', 'Use un único modo de consulta.', 422)
        start = parse_moment(interval_start, 'inicio').date()
        end = parse_moment(interval_end, 'fin').date()
        return report_interval(service, employee_id, start, end)

    if date_from is not None or date_to is not None:
        if any(value is not None for value in (contract_type_id, year, month, start_date, end_date)):
            raise problem('invalid_report_range', 'Use un único modo de consulta.', 422)
        return service.report_range(employee_id, date_from, date_to, shift_id=shift_id)
    if shift_id is not None:
        raise problem('invalid_report_range', 'Indique el periodo para evaluar el turno.', 422)
    if contract_type_id is None or year is None or month is None:
        raise problem('invalid_report_range', 'Indique las dos fechas o el contrato, año y mes.', 422)
    return service.report(employee_id, contract_type_id, year, month, start_date, end_date)
