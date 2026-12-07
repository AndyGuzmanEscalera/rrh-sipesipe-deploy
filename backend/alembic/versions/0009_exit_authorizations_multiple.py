"""Varias hojas de salida activas por funcionario y fecha."""
from alembic import op
import sqlalchemy as sa

revision = '0009_exit_authorizations_multiple'
down_revision = '0008_exit_authorizations'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_index('uq_exit_auth_active_employee_day', table_name='attendance_exit_authorizations')
    op.create_index(
        'ix_exit_auth_employee_day_active',
        'attendance_exit_authorizations',
        ['employee_id_external', 'attendance_date'],
        unique=False,
    )


def downgrade():
    op.drop_index('ix_exit_auth_employee_day_active', table_name='attendance_exit_authorizations')
    op.create_index(
        'uq_exit_auth_active_employee_day',
        'attendance_exit_authorizations',
        ['employee_id_external', 'attendance_date'],
        unique=True,
        postgresql_where=sa.text('is_active'),
    )