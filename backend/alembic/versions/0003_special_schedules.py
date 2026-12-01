"""Institutional calendar: special schedules per date with an audit trail."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0003_special_schedules'
down_revision = '0002_biometric_import_batches'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'attendance_special_schedules',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('reason', sa.String(300), nullable=False),
        sa.Column('shift_type', sa.String(20), nullable=False),
        sa.Column('entry_time', sa.Time(), nullable=False),
        sa.Column('exit_time', sa.Time(), nullable=False),
        sa.Column('second_entry_time', sa.Time(), nullable=True),
        sa.Column('second_exit_time', sa.Time(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_by_user_id_external', sa.Uuid(), nullable=True),
        sa.Column('updated_by_user_id_external', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("shift_type IN ('single','split')", name='ck_special_shift_type'),
        sa.CheckConstraint('exit_time > entry_time', name='ck_special_exit_after_entry'),
        sa.CheckConstraint("(shift_type = 'single' AND second_entry_time IS NULL AND second_exit_time IS NULL) OR "
                           "(shift_type = 'split' AND second_entry_time IS NOT NULL AND second_exit_time IS NOT NULL)",
                           name='ck_special_split_shape'),
        sa.CheckConstraint("(second_entry_time IS NULL OR second_entry_time > exit_time) AND "
                           "(second_exit_time IS NULL OR second_exit_time > second_entry_time)",
                           name='ck_special_split_order'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_attendance_special_schedules_date', 'attendance_special_schedules', ['date'])
    op.create_index('ix_attendance_special_schedules_is_active', 'attendance_special_schedules', ['is_active'])
    # Only one active special schedule may exist per date: the institutional
    # priority rule needs a single winner, never an ambiguous pair.
    op.create_index('uq_special_schedule_active_date', 'attendance_special_schedules', ['date'], unique=True,
                    postgresql_where=sa.text('is_active'))

    op.create_table(
        'attendance_special_schedule_audits',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('schedule_id', sa.Uuid(), nullable=False),
        sa.Column('action', sa.String(30), nullable=False),
        sa.Column('actor_user_id_external', sa.Uuid(), nullable=True),
        sa.Column('detail', JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_attendance_special_schedule_audits_schedule_id',
                    'attendance_special_schedule_audits', ['schedule_id'])


def downgrade():
    op.drop_index('ix_attendance_special_schedule_audits_schedule_id',
                  table_name='attendance_special_schedule_audits')
    op.drop_table('attendance_special_schedule_audits')
    op.drop_index('uq_special_schedule_active_date', table_name='attendance_special_schedules')
    op.drop_index('ix_attendance_special_schedules_is_active', table_name='attendance_special_schedules')
    op.drop_index('ix_attendance_special_schedules_date', table_name='attendance_special_schedules')
    op.drop_table('attendance_special_schedules')
