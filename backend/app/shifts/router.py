import uuid
from datetime import date
from fastapi import APIRouter,Depends
from sqlalchemy import select,or_
from app.core.security import require_permission,make_client
from app.core.errors import problem
from app.db.session import get_db
from app.shifts.models import Shift,Segment,Assignment,CalendarDay,ShiftAudit,AssignmentAudit
from app.shifts.schemas import ShiftInput,AssignmentInput,CalendarInput
from app.core.clock import local_today
from pydantic import BaseModel
from app.shifts import employee_directory, management

router=APIRouter(prefix='/rrhh',tags=['shifts'])


@router.get('/work-shifts')
def list_shifts(q:str|None=None,active:bool|None=None,db=Depends(get_db),
                actor=Depends(require_permission('rrhh.read'))):
    return management.shift_catalog(db, q, active)


@router.post('/work-shifts',status_code=201)
def create_shift(payload:management.ManagedShiftInput | ShiftInput,db=Depends(get_db),actor=Depends(require_permission('rrhh.manage'))):
    if isinstance(payload, management.ManagedShiftInput):
        return management.save_shift(db, payload, actor.id)
    row=Shift(**payload.model_dump(exclude={'segments','windows'}),
        windows=payload.model_dump(mode='json')['windows'])
    db.add(row); db.flush()
    for segment in payload.segments:
        db.add(Segment(shift_id=row.id,**segment.model_dump()))
    db.commit()
    return row



@router.put('/work-shifts/{shift_id}')
def update_shift(shift_id:uuid.UUID,payload:management.ManagedShiftInput,db=Depends(get_db),
                 actor=Depends(require_permission('rrhh.manage'))):
    return management.save_shift(db, payload, actor.id, shift_id)


@router.post('/work-shifts/{shift_id}/state')
def shift_state(shift_id:uuid.UUID,payload:management.ShiftState,db=Depends(get_db),
                actor=Depends(require_permission('rrhh.manage'))):
    return management.set_shift_active(db, shift_id, payload.is_active, actor.id)


@router.get('/work-shifts/{shift_id}/history')
def shift_history(shift_id:uuid.UUID,db=Depends(get_db),actor=Depends(require_permission('rrhh.read'))):
    management.get_shift(db, shift_id)
    return list(db.scalars(select(ShiftAudit).where(ShiftAudit.shift_id == shift_id)
                           .order_by(ShiftAudit.created_at.desc())))


@router.get('/employee-shift-assignments/active-snapshot')
def assignment_snapshot(as_of: date | None = None, db=Depends(get_db),
                        actor=Depends(require_permission('rrhh.read'))):
    snapshot = employee_directory.active_shift_snapshot(db, as_of)
    return {
        'as_of': (as_of or local_today()).isoformat(),
        'items': [
            {'employee_id': employee_id, **values}
            for employee_id, values in snapshot.items()
        ],
    }


@router.get('/employees-directory')
def employees_directory(
        page: int = 1,
        page_size: int = 50,
        search: str | None = None,
        is_active: bool | None = True,
        unit_id: uuid.UUID | None = None,
        contract_type: str | None = None,
        contract_type_unspecified: bool = False,
        shift_id: str | None = None,
        as_of: date | None = None,
        db=Depends(get_db),
        actor=Depends(require_permission('master_data.employees.read')),
        client=Depends(make_client)):
    return employee_directory.list_employees_directory(
        client, db,
        page=page,
        page_size=page_size,
        search=search,
        is_active=is_active,
        unit_id=unit_id,
        contract_type=contract_type,
        contract_unspecified=contract_type_unspecified,
        shift_filter=shift_id,
        as_of=as_of,
    )


@router.post('/employee-shift-assignments/bulk')
def bulk_replace_assignments(
        payload: employee_directory.BulkAssignmentInput,
        db=Depends(get_db),
        actor=Depends(require_permission('rrhh.manage')),
        client=Depends(make_client)):
    return employee_directory.bulk_change_assignments(db, client, payload, actor.id)


@router.get('/employee-shift-assignments')
def assignments_in_period(date_from:date,date_to:date,db=Depends(get_db),
                          actor=Depends(require_permission('rrhh.read'))):
    if date_to < date_from or (date_to - date_from).days > 366:
        raise problem('invalid_report_range', 'Seleccione un rango válido de hasta 367 días.', 422)
    return list(db.scalars(select(Assignment).where(*management.overlaps(date_from, date_to))))


@router.put('/employee-shift-assignments/{employee_id}')
def replace_assignment(employee_id:uuid.UUID,payload:management.ChangeAssignment,db=Depends(get_db),
                       actor=Depends(require_permission('rrhh.manage')),client=Depends(make_client)):
    client.get_employee(employee_id)
    assignment = management.change_assignment(db, employee_id, payload, actor.id)
    return {'saved': True, 'assignment': assignment}

@router.post('/employee-shift-assignments',status_code=201)
def assign(payload:AssignmentInput,db=Depends(get_db),actor=Depends(require_permission('rrhh.manage')),
           client=Depends(make_client)):
    client.get_employee(payload.funcionario_id_external)
    # Serialize all assignment writes; also avoids concurrent overlap races.
    from sqlalchemy import text
    db.execute(text('SELECT pg_advisory_xact_lock(73611001)'))
    shift=db.get(Shift,payload.shift_id)
    if shift is None or not shift.is_active or payload.valid_from<shift.valid_from or (
            shift.valid_to and (payload.valid_to is None or payload.valid_to>shift.valid_to)):
        raise problem('invalid_shift','Turno inexistente, inactivo o fuera de vigencia.',422)
    overlap=db.scalar(select(Assignment.id).where(Assignment.funcionario_id_external==payload.funcionario_id_external,
        Assignment.valid_from<=(payload.valid_to or date.max),
        or_(Assignment.valid_to.is_(None),Assignment.valid_to>=payload.valid_from)).limit(1))
    if overlap:
        raise problem('assignment_overlap','Las vigencias se superponen; conserve el histórico.',409)
    row=Assignment(**payload.model_dump(),assigned_by_user_id_external=actor.id)
    db.add(row);db.commit()
    return row


@router.get('/employee-shift-assignments/{employee_id}')
def assignments(employee_id:uuid.UUID,db=Depends(get_db),actor=Depends(require_permission('rrhh.read'))):
    return list(db.scalars(select(Assignment).where(Assignment.funcionario_id_external==employee_id).order_by(Assignment.valid_from)))


@router.get('/employee-shift-assignments/{employee_id}/history')
def assignment_history(employee_id:uuid.UUID,db=Depends(get_db),
                       actor=Depends(require_permission('rrhh.read'))):
    return list(db.scalars(select(AssignmentAudit).where(AssignmentAudit.funcionario_id_external == employee_id)
                           .order_by(AssignmentAudit.created_at.desc())))


class CloseAssignment(BaseModel):
    valid_to:date


@router.post('/employee-shift-assignments/{assignment_id}/close')
def close_assignment(assignment_id:uuid.UUID,payload:CloseAssignment,db=Depends(get_db),actor=Depends(require_permission('rrhh.manage'))):
    from sqlalchemy import text
    db.execute(text('SELECT pg_advisory_xact_lock(73611001)'))
    row=db.get(Assignment,assignment_id)
    if row is None: raise problem('assignment_not_found','Asignación no encontrada.',404)
    if payload.valid_to<max(local_today(),row.valid_from) or (row.valid_to and payload.valid_to>row.valid_to):
        raise problem('historical_assignment_locked','Solo puede acortar vigencia desde hoy; no se cambia el pasado.',409)
    row.valid_to=payload.valid_to
    db.commit()
    return row


@router.post('/calendar',status_code=201)
def calendar(payload:CalendarInput,db=Depends(get_db),actor=Depends(require_permission('rrhh.manage')),
             client=Depends(make_client)):
    client.get_employee(payload.funcionario_id_external)
    from sqlalchemy import text
    db.execute(text('SELECT pg_advisory_xact_lock(73611002)'))
    if db.scalar(select(CalendarDay.id).where(CalendarDay.funcionario_id_external==payload.funcionario_id_external,
            CalendarDay.date==payload.date)):
        raise problem('calendar_immutable','La fecha ya fue confirmada; no se sobrescribe.',409)
    row=CalendarDay(**payload.model_dump(),confirmed_by_user_id_external=actor.id)
    db.add(row);db.commit()
    return row
