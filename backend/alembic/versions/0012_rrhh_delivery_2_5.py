"""Hojas de salida admin, justificativos, calendario por turno, exportación masiva."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0012_rrhh_delivery_2_5'
down_revision = '0011_photo_sync_active'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_index('uq_special_schedule_active_date', table_name='attendance_special_schedules')

    op.create_table(
        'attendance_special_schedule_shifts',
        sa.Column('schedule_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('shift_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['schedule_id'], ['attendance_special_schedules.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('schedule_id', 'shift_id'),
    )
    op.create_index(
        'ix_special_schedule_shifts_shift', 'attendance_special_schedule_shifts', ['shift_id'])

    op.create_table(
        'attendance_mark_justifications',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('starts_at', sa.DateTime(), nullable=False),
        sa.Column('ends_at', sa.DateTime(), nullable=False),
        sa.Column('reason', sa.String(500), nullable=False),
        sa.Column('scope_type', sa.String(20), nullable=False),
        sa.Column('scope_shift_ids', postgresql.JSONB(), server_default='[]', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_by_user_id_external', postgresql.UUID(as_uuid=True)),
        sa.Column('updated_by_user_id_external', postgresql.UUID(as_uuid=True)),
        sa.Column('voided_by_user_id_external', postgresql.UUID(as_uuid=True)),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('voided_at', sa.DateTime(timezone=True)),
        sa.CheckConstraint('ends_at > starts_at', name='ck_mark_justification_range'),
        sa.CheckConstraint(
            "scope_type IN ('all_active','shifts','employees')",
            name='ck_mark_justification_scope'),
    )
    op.create_index(
        'ix_mark_justifications_active_interval',
        'attendance_mark_justifications',
        ['is_active', 'starts_at', 'ends_at'],
    )

    op.create_table(
        'attendance_mark_justification_employees',
        sa.Column('justification_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('employee_id_external', postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['justification_id'], ['attendance_mark_justifications.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('justification_id', 'employee_id_external'),
    )
    op.create_index(
        'ix_mark_justification_employee',
        'attendance_mark_justification_employees',
        ['employee_id_external'],
    )

    op.create_table(
        'attendance_mark_justification_audits',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('justification_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('action', sa.String(30), nullable=False),
        sa.Column('actor_user_id_external', postgresql.UUID(as_uuid=True)),
        sa.Column('detail', postgresql.JSONB(), server_default='{}', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        'attendance_bulk_export_jobs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('status', sa.String(30), server_default='pending', nullable=False, index=True),
        sa.Column('date_from', sa.Date(), nullable=False),
        sa.Column('date_to', sa.Date(), nullable=False),
        sa.Column('contract_filters', postgresql.JSONB(), server_default='[]', nullable=False),
        sa.Column('employee_plan', postgresql.JSONB(), server_default='[]', nullable=False),
        sa.Column('total_employees', sa.Integer(), server_default='0', nullable=False),
        sa.Column('processed_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('generated_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('skipped_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('error_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('incidents', postgresql.JSONB(), server_default='[]', nullable=False),
        sa.Column('zip_path', sa.String(500)),
        sa.Column('error_message', sa.String(500)),
        sa.Column('created_by_user_id_external', postgresql.UUID(as_uuid=True), index=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('started_at', sa.DateTime(timezone=True)),
        sa.Column('finished_at', sa.DateTime(timezone=True)),
        sa.Column('expires_at', sa.DateTime(timezone=True)),
    )
    op.create_index(
        'uq_bulk_export_active_user',
        'attendance_bulk_export_jobs',
        ['created_by_user_id_external'],
        unique=True,
        postgresql_where=sa.text("status IN ('pending','processing')"),
    )


def downgrade():
    op.drop_index('uq_bulk_export_active_user', table_name='attendance_bulk_export_jobs')
    op.drop_table('attendance_bulk_export_jobs')
    op.drop_table('attendance_mark_justification_audits')
    op.drop_index('ix_mark_justification_employee', table_name='attendance_mark_justification_employees')
    op.drop_table('attendance_mark_justification_employees')
    op.drop_index('ix_mark_justifications_active_interval', table_name='attendance_mark_justifications')
    op.drop_table('attendance_mark_justifications')
    op.drop_index('ix_special_schedule_shifts_shift', table_name='attendance_special_schedule_shifts')
    op.drop_table('attendance_special_schedule_shifts')
    op.create_index(
        'uq_special_schedule_active_date',
        'attendance_special_schedules',
        ['date'],
        unique=True,
        postgresql_where=sa.text('is_active'),
    )