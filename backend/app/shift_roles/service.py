"""Alta, edición y publicación de roles de turno."""
from __future__ import annotations

import uuid
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.core.errors import problem
from app.shift_roles.models import (
    STATUS_CANCELLED,
    STATUS_DRAFT,
    STATUS_PUBLISHED,
    ShiftRoleCampaign,
    ShiftRoleCampaignAudit,
    ShiftRoleMember,
    ShiftRoleMemberException,
    ShiftRoleSlot,
)


def _audit(db, campaign_id, action, actor_id, detail=None):
    db.add(
        ShiftRoleCampaignAudit(
            campaign_id=campaign_id,
            action=action,
            actor_user_id_external=actor_id,
            detail=detail or {},
        )
    )


def campaign_summary(db, row: ShiftRoleCampaign) -> dict:
  member_count = db.scalar(
      select(func.count()).select_from(ShiftRoleMember).where(ShiftRoleMember.campaign_id == row.id)
  )
  slot_count = db.scalar(
      select(func.count()).select_from(ShiftRoleSlot).where(ShiftRoleSlot.campaign_id == row.id)
  )
  return {
      'id': row.id,
      'name': row.name,
      'description': row.description,
      'valid_from': row.valid_from,
      'valid_to': row.valid_to,
      'organizational_unit_id_external': row.organizational_unit_id_external,
      'status': row.status,
      'rotator_pool': row.rotator_pool,
      'slot_count': slot_count or 0,
      'member_count': member_count or 0,
      'created_at': row.created_at,
      'updated_at': row.updated_at,
  }


def list_campaigns(db, *, status: str | None, unit_id: uuid.UUID | None, date_from: date | None, date_to: date | None):
    query = select(ShiftRoleCampaign).order_by(ShiftRoleCampaign.valid_from.desc(), ShiftRoleCampaign.name)
    if status:
        query = query.where(ShiftRoleCampaign.status == status)
    if unit_id is not None:
        query = query.where(ShiftRoleCampaign.organizational_unit_id_external == unit_id)
    if date_from is not None:
        query = query.where(ShiftRoleCampaign.valid_to >= date_from)
    if date_to is not None:
        query = query.where(ShiftRoleCampaign.valid_from <= date_to)
    return [campaign_summary(db, row) for row in db.scalars(query)]


def get_campaign(db, campaign_id: uuid.UUID) -> ShiftRoleCampaign:
    row = db.scalar(
        select(ShiftRoleCampaign)
        .where(ShiftRoleCampaign.id == campaign_id)
        .options(
            selectinload(ShiftRoleCampaign.slots),
            selectinload(ShiftRoleCampaign.members).selectinload(ShiftRoleMember.exceptions),
        )
    )
    if row is None:
        raise problem('shift_role_not_found', 'No se encontró el rol de turno.', 404)
    return row


def campaign_detail(db, campaign_id: uuid.UUID) -> dict:
    row = get_campaign(db, campaign_id)
    slots = sorted(row.slots, key=lambda item: (item.sequence, str(item.id)))
    members_by_slot: dict[uuid.UUID, list] = {slot.id: [] for slot in slots}
    for member in row.members:
        members_by_slot.setdefault(member.slot_id, []).append(member)
    return {
        **campaign_summary(db, row),
        'slots': [
            {
                'id': slot.id,
                'work_shift_id': slot.work_shift_id,
                'label': slot.label,
                'sequence': slot.sequence,
                'working_weekdays': slot.working_weekdays,
                'rest_weekdays': slot.rest_weekdays,
                'members': [
                    {
                        'id': member.id,
                        'employee_id_external': member.employee_id_external,
                        'valid_from': member.valid_from,
                        'valid_to': member.valid_to,
                        'exceptions': [
                            {
                                'id': exc.id,
                                'date': exc.date,
                                'is_rest': exc.is_rest,
                                'is_unplanned': exc.is_unplanned,
                                'target_slot_id': exc.target_slot_id,
                            }
                            for exc in member.exceptions
                        ],
                    }
                    for member in sorted(
                        members_by_slot.get(slot.id, []),
                        key=lambda item: str(item.employee_id_external),
                    )
                ],
            }
            for slot in slots
        ],
    }


def _validate_slots(payload_slots):
    if not payload_slots:
        raise problem('shift_role_empty', 'Agregue al menos un turno al rol.', 422)


def _member_active(member: ShiftRoleMember, day: date) -> bool:
    return member.valid_from <= day and (member.valid_to is None or member.valid_to >= day)


def _campaign_active(campaign: ShiftRoleCampaign, day: date) -> bool:
    return campaign.valid_from <= day <= campaign.valid_to


def validation_report(db, campaign: ShiftRoleCampaign) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    members = list(db.scalars(select(ShiftRoleMember).where(ShiftRoleMember.campaign_id == campaign.id)))
    slots = list(db.scalars(select(ShiftRoleSlot).where(ShiftRoleSlot.campaign_id == campaign.id)))
    if not slots:
        errors.append({'code': 'shift_role_empty', 'message': 'No hay turnos configurados.'})
    if campaign.valid_to < campaign.valid_from:
        errors.append({'code': 'invalid_shift_role_period', 'message': 'La vigencia del rol no es válida.'})
    seen: set[uuid.UUID] = set()
    for member in members:
        if member.employee_id_external in seen:
            errors.append(
                {
                    'code': 'shift_role_duplicate_member',
                    'employee_id': str(member.employee_id_external),
                    'message': 'El funcionario está en más de un turno del mismo rol.',
                }
            )
        seen.add(member.employee_id_external)
        if member.valid_from < campaign.valid_from or (member.valid_to or campaign.valid_to) > campaign.valid_to:
            warnings.append(
                {
                    'code': 'member_outside_campaign',
                    'employee_id': str(member.employee_id_external),
                    'message': 'La vigencia del funcionario excede el periodo del rol.',
                }
            )
        for exc in member.exceptions:
            if exc.date < campaign.valid_from or exc.date > campaign.valid_to:
                errors.append(
                    {
                        'code': 'exception_outside_campaign',
                        'employee_id': str(member.employee_id_external),
                        'date': exc.date.isoformat(),
                        'message': 'Hay asignaciones fuera del periodo del rol.',
                    }
                )
            if exc.is_rest and exc.is_unplanned:
                errors.append(
                    {
                        'code': 'invalid_exception',
                        'employee_id': str(member.employee_id_external),
                        'date': exc.date.isoformat(),
                        'message': 'Una celda no puede ser descanso y sin planificación a la vez.',
                    }
                )
    try:
        validate_no_overlap(db, campaign)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {'message': str(exc.detail)}
        item = {
            'code': detail.get('code', 'shift_role_overlap'),
            'message': detail.get('message', 'Conflicto con otro rol publicado.'),
        }
        if detail.get('employee_id'):
            item['employee_id'] = detail['employee_id']
        errors.append(item)
    by_slot: dict[uuid.UUID, int] = {}
    for member in members:
        by_slot[member.slot_id] = by_slot.get(member.slot_id, 0) + 1
    return {
        'valid': not errors,
        'errors': errors,
        'warnings': warnings,
        'summary': {
            'slot_count': len(slots),
            'member_count': len(members),
            'members_by_slot': {str(key): value for key, value in by_slot.items()},
        },
    }


def validate_no_overlap(db, campaign: ShiftRoleCampaign):
    members = list(db.scalars(select(ShiftRoleMember).where(ShiftRoleMember.campaign_id == campaign.id)))
    seen: set[uuid.UUID] = set()
    for member in members:
        if member.employee_id_external in seen:
            raise problem(
                'shift_role_duplicate_member',
                'Un funcionario no puede figurar en más de un turno del mismo rol.',
                422,
            )
        seen.add(member.employee_id_external)

    for member in members:
        member_start = max(member.valid_from, campaign.valid_from)
        member_end = min(member.valid_to or campaign.valid_to, campaign.valid_to)
        others = list(
            db.scalars(
                select(ShiftRoleMember)
                .join(ShiftRoleCampaign)
                .where(
                    ShiftRoleCampaign.status == STATUS_PUBLISHED,
                    ShiftRoleCampaign.id != campaign.id,
                    ShiftRoleMember.employee_id_external == member.employee_id_external,
                    ShiftRoleCampaign.valid_from <= member_end,
                    ShiftRoleCampaign.valid_to >= member_start,
                )
            )
        )
        for other in others:
            other_campaign = db.get(ShiftRoleCampaign, other.campaign_id)
            if other_campaign is None:
                continue
            other_start = max(other.valid_from, other_campaign.valid_from, member_start)
            other_end = min(
                other.valid_to or other_campaign.valid_to,
                other_campaign.valid_to,
                member_end,
            )
            if other_start <= other_end:
                raise HTTPException(
                    422,
                    detail={
                        'code': 'shift_role_overlap',
                        'message': 'Hay funcionarios con roles publicados superpuestos en el mismo periodo.',
                        'employee_id': str(member.employee_id_external),
                    },
                )


def _replace_campaign_children(db, row: ShiftRoleCampaign, payload) -> dict[str, uuid.UUID]:
    for child in list(row.members):
        db.delete(child)
    for child in list(row.slots):
        db.delete(child)
    db.flush()

    slot_id_map: dict[str, uuid.UUID] = {}
    pending_members: list[tuple[uuid.UUID, object]] = []
    for index, slot_payload in enumerate(payload.slots):
        slot = ShiftRoleSlot(
            campaign_id=row.id,
            work_shift_id=slot_payload.work_shift_id,
            label=slot_payload.label,
            sequence=index,
            working_weekdays=slot_payload.working_weekdays,
            rest_weekdays=slot_payload.rest_weekdays,
        )
        db.add(slot)
        db.flush()
        if slot_payload.client_key:
            slot_id_map[slot_payload.client_key] = slot.id
        slot_id_map[str(slot.id)] = slot.id
        for member_payload in slot_payload.members:
            pending_members.append((slot.id, member_payload))

    def _resolve_target_slot_id(ref: uuid.UUID | None) -> uuid.UUID | None:
        if ref is None:
            return None
        return slot_id_map.get(str(ref), ref)

    for slot_id, member_payload in pending_members:
        member = ShiftRoleMember(
            campaign_id=row.id,
            slot_id=slot_id,
            employee_id_external=member_payload.employee_id_external,
            valid_from=member_payload.valid_from or payload.valid_from,
            valid_to=member_payload.valid_to or payload.valid_to,
        )
        db.add(member)
        db.flush()
        for exc_payload in member_payload.exceptions:
            db.add(
                ShiftRoleMemberException(
                    member_id=member.id,
                    date=exc_payload.date,
                    is_rest=exc_payload.is_rest,
                    is_unplanned=exc_payload.is_unplanned,
                    target_slot_id=_resolve_target_slot_id(exc_payload.target_slot_id),
                )
            )
    return slot_id_map


def _apply_campaign_fields(row: ShiftRoleCampaign, payload, actor_id):
    row.name = payload.name
    row.description = payload.description
    row.valid_from = payload.valid_from
    row.valid_to = payload.valid_to
    row.organizational_unit_id_external = payload.organizational_unit_id_external
    row.rotator_pool = payload.rotator_pool
    row.updated_by_user_id_external = actor_id


def save_campaign(db, payload, actor_id, campaign_id: uuid.UUID | None = None):
    _validate_slots(payload.slots)
    if payload.valid_to < payload.valid_from:
        raise problem('invalid_shift_role_period', 'La vigencia del rol no es válida.', 422)

    if campaign_id is None:
        row = ShiftRoleCampaign(
            name=payload.name,
            description=payload.description,
            valid_from=payload.valid_from,
            valid_to=payload.valid_to,
            organizational_unit_id_external=payload.organizational_unit_id_external,
            rotator_pool=payload.rotator_pool,
            created_by_user_id_external=actor_id,
            updated_by_user_id_external=actor_id,
        )
        db.add(row)
        db.flush()
        action = 'created'
    else:
        row = get_campaign(db, campaign_id)
        if row.status != STATUS_DRAFT:
            raise problem('shift_role_locked', 'Solo se pueden editar roles en borrador.', 409)
        _apply_campaign_fields(row, payload, actor_id)
        action = 'updated'

    _replace_campaign_children(db, row, payload)
    _audit(db, row.id, action, actor_id, {'name': row.name})
    db.commit()
    return campaign_detail(db, row.id)


def amend_published_campaign(db, campaign_id: uuid.UUID, payload, actor_id):
    """Sustitución atómica de la planificación publicada (la vigente se conserva hasta commit)."""
    _validate_slots(payload.slots)
    if payload.valid_to < payload.valid_from:
        raise problem('invalid_shift_role_period', 'La vigencia del rol no es válida.', 422)

    reason = (payload.modification_reason or '').strip()
    if len(reason) < 5:
        raise problem(
            'modification_reason_required',
            'Indique el motivo de la modificación (mínimo 5 caracteres).',
            422,
        )

    row = get_campaign(db, campaign_id)
    if row.status != STATUS_PUBLISHED:
        raise problem(
            'shift_role_not_published',
            'Solo se pueden modificar roles en estado publicado.',
            409,
        )

    previous = {
        'name': row.name,
        'valid_from': row.valid_from.isoformat(),
        'valid_to': row.valid_to.isoformat(),
        'member_count': len(row.members),
        'slot_count': len(row.slots),
    }
    affected_employees = sorted({str(m.employee_id_external) for m in row.members})

    try:
        _apply_campaign_fields(row, payload, actor_id)
        _replace_campaign_children(db, row, payload)
        db.flush()
        report = validation_report(db, row)
        if not report['valid']:
            raise HTTPException(
                422,
                detail={
                    'code': 'shift_role_validation_failed',
                    'message': 'Revise los conflictos antes de aplicar la modificación.',
                    'errors': report['errors'],
                    'warnings': report['warnings'],
                },
            )
        new_employees = sorted(
            {str(m.employee_id_external) for m in db.scalars(
                select(ShiftRoleMember).where(ShiftRoleMember.campaign_id == row.id)
            )}
        )
        _audit(
            db,
            row.id,
            'amended',
            actor_id,
            {
                'reason': reason,
                'previous': previous,
                'affected_employee_ids': sorted(set(affected_employees) | set(new_employees)),
                'biometric_note': (
                    'La asistencia biométrica se recalcula al consultar informes; '
                    'no se alteran marcaciones, papeletas ni justificaciones.'
                ),
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return campaign_detail(db, row.id)


def publish_campaign(db, campaign_id: uuid.UUID, actor_id):
    row = get_campaign(db, campaign_id)
    if row.status != STATUS_DRAFT:
        raise problem('shift_role_locked', 'Solo los borradores pueden publicarse.', 409)
    report = validation_report(db, row)
    if not report['valid']:
        raise HTTPException(
            422,
            detail={
                'code': 'shift_role_validation_failed',
                'message': 'Revise los conflictos antes de publicar.',
                'errors': report['errors'],
                'warnings': report['warnings'],
            },
        )
    row.status = STATUS_PUBLISHED
    row.updated_by_user_id_external = actor_id
    _audit(db, row.id, 'published', actor_id)
    db.commit()
    return campaign_detail(db, row.id)


def cancel_campaign(db, campaign_id: uuid.UUID, actor_id):
    row = get_campaign(db, campaign_id)
    if row.status == STATUS_CANCELLED:
        return campaign_detail(db, row.id)
    row.status = STATUS_CANCELLED
    row.updated_by_user_id_external = actor_id
    _audit(db, row.id, 'cancelled', actor_id)
    db.commit()
    return campaign_detail(db, row.id)


def duplicate_campaign(
    db, campaign_id: uuid.UUID, actor_id, *, options=None,
):
    from app.shift_roles.schemas import DuplicateShiftRoleInput, MemberExceptionInput, MemberInput, ShiftRoleSaveInput, SlotInput

    source = get_campaign(db, campaign_id)
    options = options or DuplicateShiftRoleInput()
    new_from = options.valid_from or source.valid_from
    new_to = options.valid_to or source.valid_to
    shift_days = (new_from - source.valid_from).days
    slots_payload = []
    for slot in sorted(source.slots, key=lambda item: item.sequence):
        client_key = str(slot.id)
        members_payload = []
        for member in source.members:
            if member.slot_id != slot.id:
                continue
            m_from = member.valid_from + timedelta(days=shift_days) if options.valid_from else member.valid_from
            m_to = (member.valid_to + timedelta(days=shift_days) if member.valid_to and options.valid_from else member.valid_to)
            if m_from < new_from:
                m_from = new_from
            if m_to and m_to > new_to:
                m_to = new_to
            exceptions = [
                MemberExceptionInput(
                    date=exc.date + timedelta(days=shift_days) if options.valid_from else exc.date,
                    is_rest=exc.is_rest,
                    is_unplanned=exc.is_unplanned,
                    target_slot_id=exc.target_slot_id,
                )
                for exc in member.exceptions
                if new_from <= (exc.date + timedelta(days=shift_days) if options.valid_from else exc.date) <= new_to
            ]
            members_payload.append(
                MemberInput(
                    employee_id_external=member.employee_id_external,
                    valid_from=m_from,
                    valid_to=m_to,
                    exceptions=exceptions,
                )
            )
        slots_payload.append(
            SlotInput(
                client_key=client_key,
                work_shift_id=slot.work_shift_id,
                label=slot.label,
                working_weekdays=slot.working_weekdays,
                rest_weekdays=slot.rest_weekdays,
                members=members_payload,
            )
        )
    payload = ShiftRoleSaveInput(
        name=options.name or f'{source.name} (copia)',
        description=source.description,
        valid_from=new_from,
        valid_to=new_to,
        organizational_unit_id_external=source.organizational_unit_id_external,
        rotator_pool=source.rotator_pool,
        slots=slots_payload,
    )
    return save_campaign(db, payload, actor_id)


def preview_campaign(db, campaign_id: uuid.UUID) -> dict:
    row = get_campaign(db, campaign_id)
    return {'campaign': campaign_detail(db, campaign_id), **validation_report(db, row)}