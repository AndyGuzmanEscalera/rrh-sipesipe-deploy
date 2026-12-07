"""Metadatos de papeleta: motivo institucional, modalidad y detalle."""
from alembic import op
import sqlalchemy as sa

revision = '0010_exit_auth_papeleta'
down_revision = '0009_exit_auth_multiple'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('attendance_exit_authorizations', sa.Column('reason_code', sa.String(length=64), nullable=True))
    op.add_column('attendance_exit_authorizations', sa.Column('modality', sa.String(length=10),
                  server_default='hours', nullable=False))
    op.add_column('attendance_exit_authorizations', sa.Column('detail', sa.String(length=500), nullable=True))
    op.create_index('ix_exit_auth_employee_sheet', 'attendance_exit_authorizations',
                    ['employee_id_external', 'sheet_number'], unique=False)


def downgrade():
    op.drop_index('ix_exit_auth_employee_sheet', table_name='attendance_exit_authorizations')
    op.drop_column('attendance_exit_authorizations', 'detail')
    op.drop_column('attendance_exit_authorizations', 'modality')
    op.drop_column('attendance_exit_authorizations', 'reason_code')