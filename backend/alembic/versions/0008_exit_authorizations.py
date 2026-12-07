"""Justificaciones por hoja de salida (por funcionario y fecha de asistencia)."""
from alembic import op
import sqlalchemy as sa

revision = '0008_exit_authorizations'
down_revision = '0007_overnight_mark_reviews'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'attendance_exit_authorizations',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('employee_id_external', sa.Uuid(), nullable=False),
        sa.Column('attendance_date', sa.Date(), nullable=False),
        sa.Column('authorized_from', sa.DateTime(), nullable=False),
        sa.Column('authorized_to', sa.DateTime(), nullable=False),
        sa.Column('reason', sa.String(length=500), nullable=False),
        sa.Column('sheet_number', sa.String(length=100), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_by_user_id_external', sa.Uuid(), nullable=True),
        sa.Column('updated_by_user_id_external', sa.Uuid(), nullable=True),
        sa.Column('voided_by_user_id_external', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('voided_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint('authorized_to > authorized_from', name='ck_exit_auth_range'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_attendance_exit_authorizations_employee',
                    'attendance_exit_authorizations', ['employee_id_external'])
    op.create_index('ix_attendance_exit_authorizations_date',
                    'attendance_exit_authorizations', ['attendance_date'])
    op.create_index('ix_attendance_exit_authorizations_active',
                    'attendance_exit_authorizations', ['is_active'])
    op.create_index(
        'uq_exit_auth_active_employee_day',
        'attendance_exit_authorizations',
        ['employee_id_external', 'attendance_date'],
        unique=True,
        postgresql_where=sa.text('is_active'),
    )


def downgrade():
    op.drop_index('uq_exit_auth_active_employee_day', table_name='attendance_exit_authorizations')
    op.drop_index('ix_attendance_exit_authorizations_active', table_name='attendance_exit_authorizations')
    op.drop_index('ix_attendance_exit_authorizations_date', table_name='attendance_exit_authorizations')
    op.drop_index('ix_attendance_exit_authorizations_employee', table_name='attendance_exit_authorizations')
    op.drop_table('attendance_exit_authorizations')