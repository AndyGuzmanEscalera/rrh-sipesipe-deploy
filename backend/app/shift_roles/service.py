"""Alta, edición y publicación de roles de turno."""
from __future__ import annotations

import uuid
from datetime import date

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
                raise problem(
                    'shift_role_overlap',
                    'Hay funcionarios con roles publicados superpuestos en el mismo periodo.',
                    422,
                )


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
        row.name = payload.name
        row.description = payload.description
        row.valid_from = payload.valid_from
        row.valid_to = payload.valid_to
        row.organizational_unit_id_external = payload.organizational_unit_id_external
        row.rotator_pool = payload.rotator_pool
        row.updated_by_user_id_external = actor_id
        for child in list(row.slots):
            db.delete(child)
        for child in list(row.members):
            db.delete(child)
        db.flush()
        action = 'updated'

    slot_id_map: dict[str, uuid.UUID] = {}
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
        for member_payload in slot_payload.members:
            member = ShiftRoleMember(
                campaign_id=row.id,
                slot_id=slot.id,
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
                        target_slot_id=exc_payload.target_slot_id,
                    )
                )
    _audit(db, row.id, action, actor_id, {'name': row.name})
    db.commit()
    return campaign_detail(db, row.id)


def publish_campaign(db, campaign_id: uuid.UUID, actor_id):
    row = get_campaign(db, campaign_id)
    if row.status != STATUS_DRAFT:
        raise problem('shift_role_locked', 'Solo los borradores pueden publicarse.', 409)
    if not row.slots:
        raise problem('shift_role_empty', 'No hay turnos configurados.', 422)
    validate_no_overlap(db, row)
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


def duplicate_campaign(db, campaign_id: uuid.UUID, actor_id):
    source = get_campaign(db, campaign_id)
    from app.shift_roles.schemas import ShiftRoleSaveInput, SlotInput, MemberInput

    payload = ShiftRoleSaveInput(
        name=f'{source.name} (copia)',
        description=source.description,
        valid_from=source.valid_from,
        valid_to=source.valid_to,
        organizational_unit_id_external=source.organizational_unit_id_external,
        rotator_pool=source.rotator_pool,
        slots=[
            SlotInput(
                client_key=str(slot.id),
                work_shift_id=slot.work_shift_id,
                label=slot.label,
                working_weekdays=slot.working_weekdays,
                rest_weekdays=slot.rest_weekdays,
                members=[
                    MemberInput(
                        employee_id_external=member.employee_id_external,
                        valid_from=member.valid_from,
                        valid_to=member.valid_to,
                    )
                    for member in source.members
                    if member.slot_id == slot.id
                ],
            )
            for slot in sorted(source.slots, key=lambda item: item.sequence)
        ],
    )
    return save_campaign(db, payload, actor_id)