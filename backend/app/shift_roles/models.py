"""Roles de turno temporales (planificación por campaña, sin tocar asignación habitual)."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

STATUS_DRAFT = 'draft'
STATUS_PUBLISHED = 'published'
STATUS_CANCELLED = 'cancelled'
STATUSES = (STATUS_DRAFT, STATUS_PUBLISHED, STATUS_CANCELLED)


class ShiftRoleCampaign(Base):
    __tablename__ = 'shift_role_campaigns'
    __table_args__ = (
        CheckConstraint('valid_to >= valid_from'),
        CheckConstraint("status IN ('draft', 'published', 'cancelled')"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date] = mapped_column(Date, nullable=False)
    organizational_unit_id_external: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=STATUS_DRAFT)
    rotator_pool: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    created_by_user_id_external: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    updated_by_user_id_external: Mapped[uuid.UUID | None] = mapped_column(Uuid)

    slots: Mapped[list['ShiftRoleSlot']] = relationship(back_populates='campaign', cascade='all, delete-orphan')
    members: Mapped[list['ShiftRoleMember']] = relationship(back_populates='campaign', cascade='all, delete-orphan')
    audits: Mapped[list['ShiftRoleCampaignAudit']] = relationship(back_populates='campaign', cascade='all, delete-orphan')


class ShiftRoleSlot(Base):
    __tablename__ = 'shift_role_slots'

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    campaign_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('shift_role_campaigns.id', ondelete='CASCADE'))
    work_shift_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('work_shifts.id'), nullable=False)
    label: Mapped[str | None] = mapped_column(String(120))
    sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    working_weekdays: Mapped[int] = mapped_column(Integer, nullable=False, default=31)
    rest_weekdays: Mapped[int] = mapped_column(Integer, nullable=False, default=96)

    campaign: Mapped[ShiftRoleCampaign] = relationship(back_populates='slots')
    members: Mapped[list['ShiftRoleMember']] = relationship(back_populates='slot')


class ShiftRoleMember(Base):
    __tablename__ = 'shift_role_members'
    __table_args__ = (CheckConstraint('valid_to IS NULL OR valid_to >= valid_from'),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    campaign_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('shift_role_campaigns.id', ondelete='CASCADE'))
    slot_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('shift_role_slots.id', ondelete='CASCADE'))
    employee_id_external: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)

    campaign: Mapped[ShiftRoleCampaign] = relationship(back_populates='members')
    slot: Mapped[ShiftRoleSlot] = relationship(back_populates='members')
    exceptions: Mapped[list['ShiftRoleMemberException']] = relationship(
        back_populates='member', cascade='all, delete-orphan'
    )


class ShiftRoleMemberException(Base):
    __tablename__ = 'shift_role_member_exceptions'

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    member_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('shift_role_members.id', ondelete='CASCADE'))
    date: Mapped[date] = mapped_column(Date, nullable=False)
    is_rest: Mapped[bool] = mapped_column(default=False)
    is_unplanned: Mapped[bool] = mapped_column(default=False)
    target_slot_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey('shift_role_slots.id'))

    member: Mapped[ShiftRoleMember] = relationship(back_populates='exceptions')


class ShiftRoleRotator(Base):
    """Funcionarios rotativos permanentes: sin planificación → advertencia, no horario habitual."""

    __tablename__ = 'shift_role_rotators'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id_external: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, unique=True)
    note: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShiftRoleCampaignAudit(Base):
    __tablename__ = 'shift_role_campaign_audits'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('shift_role_campaigns.id', ondelete='CASCADE'))
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    actor_user_id_external: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    campaign: Mapped[ShiftRoleCampaign] = relationship(back_populates='audits')