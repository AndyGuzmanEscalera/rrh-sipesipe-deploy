"""Persistencia de papeletas de salida autorizadas."""
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select

from app.attendance.exit_auth_reasons import (
    EXIT_AUTH_DETAIL_REQUIRED, EXIT_AUTH_REASONS, MODALITY_DAYS, MODALITY_HOURS, reason_label,
)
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
        'reason_code': row.reason_code,
        'modality': row.modality,
        'detail': row.detail,
        'sheet_number': row.sheet_number,
        'is_active': row.is_active,
        'observation': format_observation(row),
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
        'voided_at': row.voided_at.isoformat() if row.voided_at else None,
    }


def interval_for_day(row: ExitAuthorization, day: date) -> tuple[datetime, datetime] | None:
    start = datetime.combine(day, time.min)
    end = start + timedelta(days=1)
    clipped_start = max(row.authorized_from, start)
    clipped_end = min(row.authorized_to, end)
    if clipped_start < clipped_end:
        return clipped_start, clipped_end
    return None


def active_lists_by_date(db, employee_id: uuid.UUID, start: date, end: date) -> dict[date, list[ExitAuthorization]]:
    range_start = datetime.combine(start, time.min)
    range_end = datetime.combine(end + timedelta(days=1), time.min)
    rows = list(db.scalars(
        select(ExitAuthorization).where(
            ExitAuthorization.employee_id_external == employee_id,
            ExitAuthorization.is_active.is_(True),
            ExitAuthorization.authorized_from < range_end,
            ExitAuthorization.authorized_to > range_start,
        ).order_by(ExitAuthorization.authorized_from, ExitAuthorization.created_at)
    ))
    grouped: dict[date, list[ExitAuthorization]] = defaultdict(list)
    current = start
    while current <= end:
        day_rows = [row for row in rows if interval_for_day(row, current) is not None]
        if day_rows:
            grouped[current] = day_rows
        current += timedelta(days=1)
    return dict(grouped)


def list_exit_authorizations(db, employee_id: uuid.UUID, date_from: date | None = None,
                             date_to: date | None = None, include_voided: bool = False):
    query = select(ExitAuthorization).where(
        ExitAuthorization.employee_id_external == employee_id,
    ).order_by(ExitAuthorization.authorized_from.desc(), ExitAuthorization.created_at.desc())
    if not include_voided:
        query = query.where(ExitAuthorization.is_active.is_(True))
    if date_from is not None:
        query = query.where(ExitAuthorization.authorized_to >= datetime.combine(date_from, time.min))
    if date_to is not None:
        query = query.where(ExitAuthorization.authorized_from < datetime.combine(date_to + timedelta(days=1), time.min))
    return [_row_output(row) for row in db.scalars(query)]


def active_by_date(db, employee_id: uuid.UUID, start: date, end: date) -> dict[date, ExitAuthorization]:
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


def _validate_payload(reason_code: str, modality: str, detail: str | None,
                      sheet_number: str | None, authorized_from: datetime, authorized_to: datetime):
    if reason_code not in EXIT_AUTH_REASONS:
        raise problem('invalid_exit_authorization', 'El motivo institucional no es válido.', 422)
    if modality not in (MODALITY_HOURS, MODALITY_DAYS):
        raise problem('invalid_exit_authorization', 'La modalidad no es válida.', 422)
    sheet = (sheet_number or '').strip() or None
    if authorized_to <= authorized_from:
        raise problem('invalid_exit_authorization',
                      'La fecha/hora final debe ser posterior a la inicial.', 422)
    detail_text = (detail or '').strip()
    if reason_code in EXIT_AUTH_DETAIL_REQUIRED and not detail_text:
        raise problem('exit_authorization_detail_required',
                      'El detalle o justificación es obligatorio para este motivo.', 422)
    return sheet, detail_text or None


def _overlap_query(db, employee_id: uuid.UUID, start: datetime, end: datetime,
                   exclude_id: uuid.UUID | None = None):
    query = select(ExitAuthorization).where(
        ExitAuthorization.employee_id_external == employee_id,
        ExitAuthorization.is_active.is_(True),
        ExitAuthorization.authorized_from < end,
        ExitAuthorization.authorized_to > start,
    )
    if exclude_id is not None:
        query = query.where(ExitAuthorization.id != exclude_id)
    return db.scalars(query).first()


def _duplicate_sheet(db, employee_id: uuid.UUID, sheet_number: str, exclude_id: uuid.UUID | None):
    query = select(ExitAuthorization).where(
        ExitAuthorization.employee_id_external == employee_id,
        ExitAuthorization.is_active.is_(True),
        ExitAuthorization.sheet_number == sheet_number,
    )
    if exclude_id is not None:
        query = query.where(ExitAuthorization.id != exclude_id)
    return db.scalars(query).first()


def save_exit_authorization(db, employee_id: uuid.UUID, attendance_date: date,
                            authorized_from: datetime, authorized_to: datetime,
                            reason_code: str, modality: str, detail: str | None,
                            sheet_number: str | None, actor_id: uuid.UUID,
                            authorization_id: uuid.UUID | None = None):
    sheet, detail_text = _validate_payload(
        reason_code, modality, detail, sheet_number, authorized_from, authorized_to)
    if attendance_date != authorized_from.date():
        raise problem('invalid_exit_authorization',
                      'La fecha de anclaje debe coincidir con la fecha de inicio.', 422)
    if _overlap_query(db, employee_id, authorized_from, authorized_to,
                      exclude_id=authorization_id) is not None:
        raise problem('exit_authorization_overlap',
                      'El intervalo se solapa con otra papeleta activa.', 422)
    if sheet and _duplicate_sheet(db, employee_id, sheet, exclude_id=authorization_id) is not None:
        raise problem('exit_authorization_duplicate_sheet',
                      'Ya existe una papeleta activa con ese número.', 422)
    label = reason_label(reason_code)

    if authorization_id is None:
        row = ExitAuthorization(
            employee_id_external=employee_id,
            attendance_date=attendance_date,
            authorized_from=authorized_from,
            authorized_to=authorized_to,
            reason=label,
            reason_code=reason_code,
            modality=modality,
            detail=detail_text,
            sheet_number=sheet,
            created_by_user_id_external=actor_id,
            updated_by_user_id_external=actor_id,
        )
        db.add(row)
    else:
        row = db.scalar(
            select(ExitAuthorization).where(
                ExitAuthorization.id == authorization_id,
                ExitAuthorization.employee_id_external == employee_id,
            )
        )
        if row is None or not row.is_active:
            raise problem('exit_authorization_not_found', 'No se encontró la papeleta activa.', 404)
        row.attendance_date = attendance_date
        row.authorized_from = authorized_from
        row.authorized_to = authorized_to
        row.reason = label
        row.reason_code = reason_code
        row.modality = modality
        row.detail = detail_text
        row.sheet_number = sheet
        row.updated_by_user_id_external = actor_id
    db.commit()
    db.refresh(row)
    return _row_output(row)


def upsert_exit_authorization(db, employee_id: uuid.UUID, attendance_date: date,
                              authorized_from: datetime, authorized_to: datetime,
                              reason: str, sheet_number: str | None, actor_id: uuid.UUID,
                              authorization_id: uuid.UUID | None = None,
                              reason_code: str | None = None, modality: str = MODALITY_HOURS,
                              detail: str | None = None):
    code = reason_code or 'other'
    if code not in EXIT_AUTH_REASONS:
        code = 'other'
    return save_exit_authorization(
        db, employee_id, attendance_date, authorized_from, authorized_to,
        code, modality, detail or reason, sheet_number, actor_id,
        authorization_id=authorization_id,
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
        raise problem('exit_authorization_not_found', 'No se encontró la papeleta activa.', 404)
    row.is_active = False
    row.voided_by_user_id_external = actor_id
    row.voided_at = datetime.now(timezone.utc)
    row.updated_by_user_id_external = actor_id
    db.commit()
    db.refresh(row)
    return _row_output(row)


def _employee_directory(client, *, search=None, contract_type=None, is_active=None):
    """Collect employee rows from Correspondencia (paginated)."""
    matched = []
    page = 1
    total_pages = 1
    params = {'page_size': 100, 'include_deleted': True}
    if search:
        params['search'] = search.strip()
    if contract_type:
        params['contract_type'] = contract_type
    if is_active is not None:
        params['is_active'] = is_active
    while page <= total_pages:
        rows, current, pages = client.list_employees(page=page, **params)
        total_pages = max(pages, total_pages)
        if current != page:
            break
        matched.extend(rows)
        page += 1
    return matched


def list_exit_authorizations_admin(
        db, client, *, page=1, page_size=50, search=None, date_from=None, date_to=None,
        reason_code=None, contract_type=None, is_active=None, include_voided=False):
    if page < 1 or page_size < 1 or page_size > 200:
        raise problem('invalid_pagination', 'Página o tamaño inválido.', 422)
    directory = _employee_directory(client)
    employee_by_id = {employee.id: employee for employee in directory}

    query = select(ExitAuthorization).order_by(
        ExitAuthorization.authorized_from.desc(), ExitAuthorization.created_at.desc())
    if not include_voided:
        query = query.where(ExitAuthorization.is_active.is_(True))
    elif is_active is not None:
        query = query.where(ExitAuthorization.is_active.is_(is_active))
    if reason_code:
        query = query.where(ExitAuthorization.reason_code == reason_code)
    if date_from is not None:
        query = query.where(
            ExitAuthorization.authorized_to >= datetime.combine(date_from, time.min))
    if date_to is not None:
        query = query.where(
            ExitAuthorization.authorized_from < datetime.combine(date_to + timedelta(days=1), time.min))
    if contract_type:
        employee_ids = {employee.id for employee in directory
                        if (employee.contract_type or '').casefold() == contract_type.casefold()}
        query = query.where(ExitAuthorization.employee_id_external.in_(employee_ids))
    if search and search.strip():
        from unicodedata import combining, normalize
        from sqlalchemy import or_

        def fold(value):
            return ''.join(char for char in normalize('NFKD', value.casefold())
                           if not combining(char))

        needle = fold(search.strip())
        employee_ids = {
            row.id for row in directory if needle in fold(
                f'{row.first_name} {row.last_name} {row.document_number or ""}')
        }
        accent_chars = 'áéíóúüñ'
        detail = func.translate(func.lower(ExitAuthorization.detail), accent_chars, 'aeiouun')
        reason = func.translate(func.lower(ExitAuthorization.reason), accent_chars, 'aeiouun')
        reason_codes = [code for code, label in EXIT_AUTH_REASONS.items() if needle in fold(label)]
        query = query.where(or_(ExitAuthorization.employee_id_external.in_(employee_ids),
                                detail.contains(needle, autoescape=True),
                                reason.contains(needle, autoescape=True),
                                ExitAuthorization.reason_code.in_(reason_codes)))

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = list(db.scalars(query.offset((page - 1) * page_size).limit(page_size)))
    items = []
    for row in rows:
        payload = _row_output(row)
        employee = employee_by_id.get(row.employee_id_external)
        if employee is not None:
            payload['employee_name'] = f'{employee.first_name} {employee.last_name}'.strip()
            payload['employee_ci'] = employee.document_number
            payload['contract_type'] = employee.contract_type
        else:
            payload['employee_name'] = None
            payload['employee_ci'] = None
            payload['contract_type'] = None
        items.append(payload)
    total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
    return {'page': page, 'page_size': page_size, 'total': total, 'total_pages': total_pages, 'items': items}


def void_exit_authorization_admin(db, authorization_id: uuid.UUID, actor_id: uuid.UUID):
    row = db.scalar(select(ExitAuthorization).where(
        ExitAuthorization.id == authorization_id, ExitAuthorization.is_active.is_(True)))
    if row is None:
        raise problem('exit_authorization_not_found', 'No se encontró la papeleta activa.', 404)
    row.is_active = False
    row.voided_by_user_id_external = actor_id
    row.voided_at = datetime.now(timezone.utc)
    row.updated_by_user_id_external = actor_id
    db.commit()
    db.refresh(row)
    return _row_output(row)


def save_exit_authorization_admin(db, client, employee_id: uuid.UUID, attendance_date: date,
                                  authorized_from: datetime, authorized_to: datetime,
                                  reason_code: str, modality: str, detail: str | None,
                                  sheet_number: str | None, actor_id: uuid.UUID,
                                  authorization_id: uuid.UUID | None = None):
    client.get_employee(employee_id)
    return save_exit_authorization(
        db, employee_id, attendance_date, authorized_from, authorized_to,
        reason_code, modality, detail, sheet_number, actor_id,
        authorization_id=authorization_id,
    )


def format_observation(row: ExitAuthorization) -> str:
    label = reason_label(row.reason_code, row.reason)
    if row.modality == MODALITY_DAYS and row.authorized_to.date() > row.authorized_from.date():
        start = row.authorized_from.strftime('%d/%m %H:%M')
        end = row.authorized_to.strftime('%d/%m %H:%M')
    else:
        start = row.authorized_from.strftime('%H:%M')
        end = row.authorized_to.strftime('%H:%M')
    text = f'Papeleta — {label} ({start}–{end})'
    detail = (row.detail or '').strip()
    if detail:
        text = f'{text}: {detail}'
    return text