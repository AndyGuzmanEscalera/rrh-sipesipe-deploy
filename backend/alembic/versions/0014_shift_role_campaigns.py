"""Roles de turno temporales (campañas publicadas, slots y miembros)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = '0014_shift_role_campaigns'
down_revision = '0013_export_format'


def upgrade():
    op.create_table(
        'shift_role_campaigns',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('description', sa.Text()),
        sa.Column('valid_from', sa.Date(), nullable=False),
        sa.Column('valid_to', sa.Date(), nullable=False),
        sa.Column('organizational_unit_id_external', sa.Uuid()),
        sa.Column('status', sa.String(20), nullable=False, server_default='draft'),
        sa.Column('rotator_pool', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('created_by_user_id_external', sa.Uuid()),
        sa.Column('updated_by_user_id_external', sa.Uuid()),
        sa.CheckConstraint('valid_to >= valid_from'),
        sa.CheckConstraint("status IN ('draft', 'published', 'cancelled')"),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_shift_role_campaigns_status', 'shift_role_campaigns', ['status', 'valid_from'])
    op.create_table(
        'shift_role_slots',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('campaign_id', sa.Uuid(), sa.ForeignKey('shift_role_campaigns.id', ondelete='CASCADE'), nullable=False),
        sa.Column('work_shift_id', sa.Uuid(), sa.ForeignKey('work_shifts.id'), nullable=False),
        sa.Column('label', sa.String(120)),
        sa.Column('sequence', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('working_weekdays', sa.Integer(), nullable=False, server_default='31'),
        sa.Column('rest_weekdays', sa.Integer(), nullable=False, server_default='96'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'shift_role_members',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('campaign_id', sa.Uuid(), sa.ForeignKey('shift_role_campaigns.id', ondelete='CASCADE'), nullable=False),
        sa.Column('slot_id', sa.Uuid(), sa.ForeignKey('shift_role_slots.id', ondelete='CASCADE'), nullable=False),
        sa.Column('employee_id_external', sa.Uuid(), nullable=False),
        sa.Column('valid_from', sa.Date(), nullable=False),
        sa.Column('valid_to', sa.Date()),
        sa.CheckConstraint('valid_to IS NULL OR valid_to >= valid_from'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_shift_role_members_employee', 'shift_role_members', ['employee_id_external', 'valid_from'])
    op.create_table(
        'shift_role_member_exceptions',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('member_id', sa.Uuid(), sa.ForeignKey('shift_role_members.id', ondelete='CASCADE'), nullable=False),
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('is_rest', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('target_slot_id', sa.Uuid(), sa.ForeignKey('shift_role_slots.id')),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('member_id', 'date', name='uq_shift_role_member_exception_day'),
    )
    op.create_table(
        'shift_role_rotators',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id_external', sa.Uuid(), nullable=False, unique=True),
        sa.Column('note', sa.String(300)),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        'shift_role_campaign_audits',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('campaign_id', sa.Uuid(), sa.ForeignKey('shift_role_campaigns.id', ondelete='CASCADE'), nullable=False),
        sa.Column('action', sa.String(40), nullable=False),
        sa.Column('actor_user_id_external', sa.Uuid(), nullable=False),
        sa.Column('detail', JSONB(), nullable=False, server_default='{}'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table('shift_role_campaign_audits')
    op.drop_table('shift_role_rotators')
    op.drop_table('shift_role_member_exceptions')
    op.drop_table('shift_role_members')
    op.drop_table('shift_role_slots')
    op.drop_table('shift_role_campaigns')