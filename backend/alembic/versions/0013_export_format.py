"""Persist the requested format for pending and completed export jobs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = '0013_export_format'
down_revision = '0012_rrhh_delivery_2_5'


def upgrade():
    op.add_column('attendance_bulk_export_jobs',
                  sa.Column('output_format', sa.String(3), server_default='zip', nullable=False))
    op.create_table(
        'attendance_workday_activation_audit',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('employee_id', sa.Uuid, nullable=False),
        sa.Column('day', sa.Date, nullable=False),
        sa.Column('is_active', sa.Boolean, nullable=False),
        sa.Column('reason', sa.String(300)),
        sa.Column('actor_user_id', sa.Uuid, nullable=False),
        sa.Column('record_ids', JSONB, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_attendance_workday_activation_scope', 'attendance_workday_activation_audit',
                    ['employee_id', 'day', 'id'])


def downgrade():
    op.drop_table('attendance_workday_activation_audit')
    op.drop_column('attendance_bulk_export_jobs', 'output_format')
