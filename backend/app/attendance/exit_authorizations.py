"""Persistencia de hojas de salida autorizadas."""
import uuid
from collections import defaultdict
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.attendance.models import ExitAuthorization
from app.core.errors import problem


def _row_output(row: ExitAuthorization) -> dict:
    return {
        'id': str(row.id),
        'employee_id': str(row.employee_id_external),
        'attendance_date': row.attendance_date.isoformat(),
        'authorized_from': row.authorized_from.isoformat(sep='T', timespec='seconds'),
        'authorized_to': row.authorized_to.isoformat(sep='T', timespec='seconds'),
        'reason': row.reason,
        'sheet_number': row.sheet_number,
        'is_active': row.is_active,
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
        'voided_at': row.voided_at.isoformat() if row.voided_at else None,
    }


def active_lists_by_date(db, employee_id: uuid.UUID, start: date, end: date) -> dict[date, list[ExitAuthorization]]:
    rows = db.scalars(
        select(ExitAuthorization).where(
            ExitAuthorization.employee_id_external == employee_id,
            ExitAuthorization.attendance_date >= start,
            ExitAuthorization.attendance_date <= end,
            ExitAuthorization.is_active.is_(True),
        ).order_by(
            ExitAuthorization.attendance_date,
            ExitAuthorization.authorized_from,
            ExitAuthorization.created_at,
        )
    )
    grouped: dict[date, list[ExitAuthorization]] = defaultdict(list)
    for row in rows:
        grouped[row.attendance_date].append(row)
    return dict(grouped)


def active_by_date(db, employee_id: uuid.UUID, start: date, end: date) -> dict[date, ExitAuthorization]:
    """Compatibilidad: primer registro activo por fecha."""
    grouped = active_lists_by_date(db, employee_id, start, end)
    return {day: items[0] for day, items in grouped.items() if items}


def parse_local_moment(value: str, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise problem('invalid_exit_authorization', f'Fecha/hora {label} inválida.', 422) from exc
    if parsed.tzinfo is not None or parsed.microsecond:
        raise problem('invalid_exit_authorization',
                      f'Use hora local sin zona horaria para {label}.', 422)
    return parsed


def _validate_interval(attendance_date: date, authorized_from: datetime, authorized_to: datetime):
    if authorized_to <= authorized_from:
        raise problem('invalid_exit_authorization',
                      'La hora de retorno debe ser posterior a la hora de salida.', 422)
    if authorized_from.date() != attendance_date and authorized_to.date() != attendance_date:
        if not (authorized_from.date() <= attendance_date <= authorized_to.date()):
            raise problem('invalid_exit_authorization',
                          'El intervalo debe corresponder a la fecha de asistencia.', 422)


def _overlap_query(db, employee_id: uuid.UUID, attendance_date: date, start: datetime, end: datetime,
                   exclude_id: uuid.UUID | None = None):
    query = select(ExitAuthorization).where(
        ExitAuthorization.employee_id_external == employee_id,
        ExitAuthorization.attendance_date == attendance_date,
        ExitAuthorization.is_active.is_(True),
        ExitAuthorization.authorized_from < end,
        ExitAuthorization.authorized_to > start,
    )
    if exclude_id is not None:
        query = query.where(ExitAuthorization.id != exclude_id)
    return db.scalars(query).first()


def save_exit_authorization(db, employee_id: uuid.UUID, attendance_date: date,
                            authorized_from: datetime, authorized_to: datetime,
                            reason: str, sheet_number: str | None, actor_id: uuid.UUID,
                            authorization_id: uuid.UUID | None = None):
    reason = (reason or '').strip()
    if not reason:
        raise problem('exit_authorization_reason_required', 'El motivo es obligatorio.', 422)
    _validate_interval(attendance_date, authorized_from, authorized_to)
    sheet_number = sheet_number.strip() if sheet_number and sheet_number.strip() else None
    if _overlap_query(db, employee_id, attendance_date, authorized_from, authorized_to,
                      exclude_id=authorization_id) is not None:
        raise problem('exit_authorization_overlap',
                      'El intervalo se solapa con otra hoja de salida activa.', 422)

    if authorization_id is None:
        row = ExitAuthorization(
            employee_id_external=employee_id,
            attendance_date=attendance_date,
            authorized_from=authorized_from,
            authorized_to=authorized_to,
            reason=reason,
            sheet_number=sheet_number,
            created_by_user_id_external=actor_id,
            updated_by_user_id_external=actor_id,
        )
        db.add(row)
    else:
        row = db.scalar(
            select(ExitAuthorization).where(
                ExitAuthorization.id == authorization_id,
                ExitAuthorization.employee_id_external == employee_id,
                ExitAuthorization.attendance_date == attendance_date,
            )
        )
        if row is None:
            raise problem('exit_authorization_not_found', 'No se encontró la autorización.', 404)
        if not row.is_active:
            raise problem('exit_authorization_not_found', 'La autorización ya está anulada.', 404)
        row.authorized_from = authorized_from
        row.authorized_to = authorized_to
        row.reason = reason
        row.sheet_number = sheet_number
        row.updated_by_user_id_external = actor_id
    db.commit()
    db.refresh(row)
    return _row_output(row)


def upsert_exit_authorization(db, employee_id: uuid.UUID, attendance_date: date,
                              authorized_from: datetime, authorized_to: datetime,
                              reason: str, sheet_number: str | None, actor_id: uuid.UUID,
                              authorization_id: uuid.UUID | None = None):
    return save_exit_authorization(
        db, employee_id, attendance_date, authorized_from, authorized_to,
        reason, sheet_number, actor_id, authorization_id=authorization_id,
    )


def void_exit_authorization(db, employee_id: uuid.UUID, attendance_date: date, actor_id: uuid.UUID):
    rows = list(db.scalars(
        select(ExitAuthorization).where(
            ExitAuthorization.employee_id_external == employee_id,
            ExitAuthorization.attendance_date == attendance_date,
            ExitAuthorization.is_active.is_(True),
        )
    ))
    if not rows:
        raise problem('exit_authorization_not_found', 'No hay una justificación activa.', 404)
    for row in rows:
        row.is_active = False
        row.voided_by_user_id_external = actor_id
        row.voided_at = datetime.now(timezone.utc)
        row.updated_by_user_id_external = actor_id
    db.commit()
    db.refresh(rows[0])
    return _row_output(rows[0])


def void_exit_authorization_by_id(db, employee_id: uuid.UUID, authorization_id: uuid.UUID,
                                  actor_id: uuid.UUID):
    row = db.scalar(
        select(ExitAuthorization).where(
            ExitAuthorization.id == authorization_id,
            ExitAuthorization.employee_id_external == employee_id,
            ExitAuthorization.is_active.is_(True),
        )
    )
    if row is None:
        raise problem('exit_authorization_not_found', 'No se encontró la autorización activa.', 404)
    row.is_active = False
    row.voided_by_user_id_external = actor_id
    row.voided_at = datetime.now(timezone.utc)
    row.updated_by_user_id_external = actor_id
    db.commit()
    db.refresh(row)
    return _row_output(row)


def format_observation(row: ExitAuthorization) -> str:
    start = row.authorized_from.strftime('%H:%M')
    end = row.authorized_to.strftime('%H:%M')
    base = f'Hoja de salida autorizada de {start} a {end} - {row.reason.strip()}'
    if row.sheet_number:
        return f'{base} (N. {row.sheet_number})'
    return base