"""Resolución de horario efectivo por rol de turno publicado."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import or_, select

from app.attendance.evaluation_models import DaySchedule
from app.shift_roles.models import (
    STATUS_PUBLISHED,
    ShiftRoleCampaign,
    ShiftRoleMember,
    ShiftRoleMemberException,
    ShiftRoleRotator,
    ShiftRoleSlot,
)
from app.shift_roles.weekdays import plan_kind
from app.shifts.repository import ShiftRepository


@dataclass(frozen=True)
class ResolvedShiftRoleDay:
    campaign_id: uuid.UUID
    campaign_name: str
    slot_id: uuid.UUID | None
    slot_label: str | None
    kind: str


class ShiftRoleResolver:
    def __init__(self, db):
        self.db = db
        self._shifts = ShiftRepository(db)

    def _members(self, employee_id: uuid.UUID, start: date, end: date):
        return list(
            self.db.scalars(
                select(ShiftRoleMember)
                .join(ShiftRoleCampaign)
                .where(
                    ShiftRoleCampaign.status == STATUS_PUBLISHED,
                    ShiftRoleCampaign.valid_from <= end,
                    ShiftRoleCampaign.valid_to >= start,
                    ShiftRoleMember.employee_id_external == employee_id,
                    ShiftRoleMember.valid_from <= end,
                    or_(ShiftRoleMember.valid_to.is_(None), ShiftRoleMember.valid_to >= start),
                )
            )
        )

    def _slots_by_campaign(self, campaign_ids: set[uuid.UUID]) -> dict[uuid.UUID, dict[uuid.UUID, ShiftRoleSlot]]:
        if not campaign_ids:
            return {}
        rows = self.db.scalars(select(ShiftRoleSlot).where(ShiftRoleSlot.campaign_id.in_(campaign_ids)))
        result: dict[uuid.UUID, dict[uuid.UUID, ShiftRoleSlot]] = {}
        for row in rows:
            result.setdefault(row.campaign_id, {})[row.id] = row
        return result

    def _exceptions(self, member_ids: set[uuid.UUID]) -> dict[tuple[uuid.UUID, date], ShiftRoleMemberException]:
        if not member_ids:
            return {}
        rows = self.db.scalars(
            select(ShiftRoleMemberException).where(ShiftRoleMemberException.member_id.in_(member_ids))
        )
        return {(row.member_id, row.date): row for row in rows}

    def _campaigns(self, campaign_ids: set[uuid.UUID]) -> dict[uuid.UUID, ShiftRoleCampaign]:
        if not campaign_ids:
            return {}
        rows = self.db.scalars(select(ShiftRoleCampaign).where(ShiftRoleCampaign.id.in_(campaign_ids)))
        return {row.id: row for row in rows}

    def _active_member(self, members: list[ShiftRoleMember], day: date) -> ShiftRoleMember | None:
        active = [
            row
            for row in members
            if row.valid_from <= day and (row.valid_to is None or row.valid_to >= day)
        ]
        if len(active) > 1:
            return active[0]
        return active[0] if active else None

    def _rest_schedule(self, day: date, campaign: ShiftRoleCampaign):
        meta = ResolvedShiftRoleDay(campaign.id, campaign.name, None, None, 'rest')
        return (
            DaySchedule(day=day, shift_id='nonworking', name='Descanso programado (rol de turno)'),
            (),
            meta,
        )

    def _unplanned_meta(self, campaign: ShiftRoleCampaign, slot: ShiftRoleSlot | None):
        return ResolvedShiftRoleDay(
            campaign.id,
            campaign.name,
            slot.id if slot else None,
            slot.label if slot else None,
            'unplanned',
        )

    def resolve_day(
        self,
        employee_id: uuid.UUID,
        day: date,
        *,
        members: list[ShiftRoleMember] | None = None,
        slots_by_campaign: dict | None = None,
        exceptions: dict | None = None,
        campaigns: dict | None = None,
    ) -> tuple[DaySchedule | None, tuple[str, ...], ResolvedShiftRoleDay | None]:
        members = members if members is not None else self._members(employee_id, day, day)
        if not members:
            if self.db.scalar(select(ShiftRoleRotator).where(ShiftRoleRotator.employee_id_external == employee_id)):
                return None, ('shift_role_pending',), ResolvedShiftRoleDay(
                    uuid.UUID(int=0),
                    'Rotativo permanente',
                    None,
                    None,
                    'pending',
                )
            return None, (), None

        member = self._active_member(members, day)
        if member is None:
            return None, (), None

        campaign_ids = {row.campaign_id for row in members}
        campaigns = campaigns or self._campaigns(campaign_ids)
        campaign = campaigns.get(member.campaign_id)
        if campaign is None or campaign.status != STATUS_PUBLISHED:
            return None, (), None
        if day < campaign.valid_from or day > campaign.valid_to:
            return None, (), None

        slots_by_campaign = slots_by_campaign or self._slots_by_campaign(campaign_ids)
        slot_map = slots_by_campaign.get(member.campaign_id, {})
        exceptions = exceptions or self._exceptions({row.id for row in members})
        exception = exceptions.get((member.id, day))
        home_slot = slot_map.get(member.slot_id)

        if exception is not None:
            if exception.is_unplanned:
                return None, (), self._unplanned_meta(campaign, home_slot)
            if exception.is_rest:
                return self._rest_schedule(day, campaign)
            if exception.target_slot_id:
                slot = slot_map.get(exception.target_slot_id)
            else:
                slot = home_slot
        else:
            slot = home_slot

        if slot is None:
            return None, ('shift_role_pending',), ResolvedShiftRoleDay(
                campaign.id, campaign.name, None, None, 'pending'
            )

        if exception is None:
            kind = plan_kind(day, slot.working_weekdays, slot.rest_weekdays)
            if kind == 'unplanned':
                return None, (), self._unplanned_meta(campaign, slot)
            if kind == 'rest':
                return self._rest_schedule(day, campaign)

        templates, _ = self._shifts.template_schedules(slot.work_shift_id, [day])
        schedule, issues = templates[day]
        label = slot.label or (schedule.name if schedule else None)
        if schedule is not None:
            schedule = schedule.model_copy(update={'name': f'{campaign.name} — {label or schedule.name}'})
        meta = ResolvedShiftRoleDay(campaign.id, campaign.name, slot.id, slot.label, 'shift_role')
        return schedule, issues, meta

    def apply_to_schedules(
        self, employee_id: uuid.UUID, span: list[date], base: dict[date, tuple]
    ) -> tuple[dict[date, tuple], tuple[str, ...], dict[date, ResolvedShiftRoleDay]]:
        if not span:
            return base, (), {}
        start, end = span[0], span[-1]
        members = self._members(employee_id, start, end)
        if not members:
            rotator = self.db.scalar(
                select(ShiftRoleRotator).where(ShiftRoleRotator.employee_id_external == employee_id)
            )
            meta_by_day: dict[date, ResolvedShiftRoleDay] = {}
            if rotator:
                for day in span:
                    if day.weekday() < 5:
                        base[day] = (None, ('shift_role_pending',))
                        meta_by_day[day] = ResolvedShiftRoleDay(
                            uuid.UUID(int=0), 'Rotativo permanente', None, None, 'pending'
                        )
            return base, (), meta_by_day

        campaign_ids = {row.campaign_id for row in members}
        campaigns = self._campaigns(campaign_ids)
        slots_by_campaign = self._slots_by_campaign(campaign_ids)
        exceptions = self._exceptions({row.id for row in members})
        names: set[str] = set()
        meta_by_day: dict[date, ResolvedShiftRoleDay] = {}
        result = dict(base)
        for day in span:
            schedule, issues, meta = self.resolve_day(
                employee_id,
                day,
                members=members,
                slots_by_campaign=slots_by_campaign,
                exceptions=exceptions,
                campaigns=campaigns,
            )
            if meta is None:
                continue
            meta_by_day[day] = meta
            if meta.kind == 'unplanned':
                continue
            if meta.kind == 'shift_role' and schedule is not None:
                names.add(schedule.name)
            entry = result.get(day)
            calendar_nonworking = (
                entry is not None and entry[0] is not None and entry[0].shift_id == 'nonworking' and meta.kind != 'rest'
            )
            if calendar_nonworking:
                continue
            if meta.kind == 'rest':
                result[day] = (schedule, issues)
            elif schedule is not None:
                result[day] = (schedule, issues)
        return result, tuple(sorted(names)), meta_by_day