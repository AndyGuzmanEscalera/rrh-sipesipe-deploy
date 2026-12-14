import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.attendance.exit_authorizations import (
    list_exit_authorizations, parse_local_moment,
    save_exit_authorization as persist_exit_authorization,
    void_exit_authorization, void_exit_authorization_by_id,
)
from app.attendance.evaluation_models import IndividualReport
from app.attendance.interval import parse_moment, report_interval
from app.attendance.models import MarkReview, WorkdayActivationAudit
from app.core.errors import problem
from app.core.security import make_client, require_permission
from app.db.session import get_db
from app.reports.service import ReportService
from app.shifts.repository import resolve_evaluation_shift_id

router = APIRouter(tags=['reports'])


class MarkReviewInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    reason: str = Field(min_length=1, max_length=300)
    decisions: dict[str, Literal['active', 'inactive', 'morning_entry', 'morning_exit',
                                 'afternoon_entry', 'final_exit']] = Field(max_length=1000)


class ExitAuthorizationInput(BaseModel):
    id: uuid.UUID | None = None
    authorized_from: str
    authorized_to: str
    reason_code: str = Field(min_length=1, max_length=64)
    modality: Literal['hours', 'days'] = 'hours'
    detail: str | None = Field(default=None, max_length=500)
    sheet_number: str | None = Field(default=None, max_length=100)
    reason: str | None = Field(default=None, max_length=500)


class WorkdayActivationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    is_active: bool
    reason: str | None = Field(default=None, max_length=300)


@router.put('/rrhh/attendance/employees/{employee_id}/days/{day}/activation')
def activate_workday(employee_id: uuid.UUID, day: date, payload: WorkdayActivationInput,
                     db=Depends(get_db), actor=Depends(require_permission('rrhh.manage')),
                     client=Depends(make_client)):
    if not payload.is_active and not payload.reason:
        raise problem('activation_reason_required', 'Indique el motivo de desactivación.', 422)
    scope = f'workday-activation:{employee_id}:{day}'
    db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))'), {'scope': scope})
    result = ReportService(db, client).report_range(employee_id, day, day).days[0]
    if result.workday_marks_active != payload.is_active:
        db.add(WorkdayActivationAudit(employee_id=employee_id, day=day,
                                     is_active=payload.is_active, reason=payload.reason,
                                     actor_user_id=actor.id,
                                     record_ids=[mark.record_id for mark in result.original_records]))
        db.commit()
    return {'workday_marks_active': payload.is_active}


@router.put('/rrhh/attendance/employees/{employee_id}/shifts/{shift_id}/days/{day}/review')
def review_marks(employee_id: uuid.UUID, shift_id: uuid.UUID, day: date, payload: MarkReviewInput,
                 db=Depends(get_db), actor=Depends(require_permission('rrhh.manage')),
                 client=Depends(make_client)):
    effective_shift = resolve_evaluation_shift_id(db, employee_id)
    if effective_shift is None:
        raise problem('employee_shift_source', 'El funcionario no tiene un turno asignado vigente.', 422)
    if shift_id != effective_shift:
        raise problem('invalid_review_shift', 'La revisión debe usar el turno actualmente asignado.', 422)
    scope = f'{employee_id}:{effective_shift}:{day}'
    db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))'), {'scope': scope})
    result = ReportService(db, client).report_range(
        employee_id, day, day, shift_id=effective_shift).days[0]
    records = {mark.record_id: mark for mark in result.original_records}
    order = {event.kind.value: index for index, event in enumerate(result.schedule.events)} if result.schedule else {}
    assigned = {}
    for record_id, decision in payload.decisions.items():
        if record_id not in records:
            raise problem('invalid_review_record', 'La marcación no pertenece a esta jornada.', 422)
        if decision in ('active', 'inactive'):
            continue
        if decision not in order or decision in assigned:
            raise problem('invalid_review_slot', 'Cada horario admite una sola marcación.', 422)
        assigned[decision] = records[record_id].timestamp
    stamps = [assigned[kind] for kind in order if kind in assigned]
    if any(left >= right for left, right in zip(stamps, stamps[1:])):
        raise problem('invalid_review_order', 'Ordene las marcaciones de entrada y salida cronológicamente.', 422)
    db.add(MarkReview(employee_id=employee_id, shift_id=effective_shift, day=day,
                      decisions=payload.decisions, reason=payload.reason, actor_user_id=actor.id))
    db.commit()
    return {'status': 'saved'}


@router.get('/rrhh/attendance/employees/{employee_id}/report', response_model=IndividualReport)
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


@router.put('/rrhh/attendance/employees/{employee_id}/days/{day}/exit-authorization')
def save_exit_authorization(employee_id: uuid.UUID, day: date, payload: ExitAuthorizationInput,
                            db=Depends(get_db), actor=Depends(require_permission('rrhh.manage'))):
    start = parse_local_moment(payload.authorized_from, 'inicial')
    end = parse_local_moment(payload.authorized_to, 'final')
    return persist_exit_authorization(
        db, employee_id, day, start, end, payload.reason_code, payload.modality,
        payload.detail, payload.sheet_number, actor.id, authorization_id=payload.id)


@router.delete('/rrhh/attendance/employees/{employee_id}/days/{day}/exit-authorization')
def annul_exit_authorization(employee_id: uuid.UUID, day: date,
                             db=Depends(get_db), actor=Depends(require_permission('rrhh.manage'))):
    return void_exit_authorization(db, employee_id, day, actor.id)


@router.delete('/rrhh/attendance/employees/{employee_id}/exit-authorization/{authorization_id}')
def annul_exit_authorization_by_id(employee_id: uuid.UUID, authorization_id: uuid.UUID,
                                   db=Depends(get_db),
                                   actor=Depends(require_permission('rrhh.manage'))):
    return void_exit_authorization_by_id(db, employee_id, authorization_id, actor.id)


@router.get('/rrhh/attendance/employees/{employee_id}/exit-authorizations')
def employee_exit_authorizations(employee_id: uuid.UUID,
                                 date_from: date | None = None, date_to: date | None = None,
                                 include_voided: bool = Query(default=False),
                                 db=Depends(get_db),
                                 actor=Depends(require_permission('rrhh.read'))):
    return list_exit_authorizations(db, employee_id, date_from, date_to, include_voided)


@router.put('/rrhh/attendance/employees/{employee_id}/exit-authorizations')
def save_employee_exit_authorization(employee_id: uuid.UUID, payload: ExitAuthorizationInput,
                                     db=Depends(get_db),
                                     actor=Depends(require_permission('rrhh.manage'))):
    start = parse_local_moment(payload.authorized_from, 'inicial')
    end = parse_local_moment(payload.authorized_to, 'final')
    anchor = start.date()
    return persist_exit_authorization(
        db, employee_id, anchor, start, end, payload.reason_code, payload.modality,
        payload.detail, payload.sheet_number, actor.id, authorization_id=payload.id)
