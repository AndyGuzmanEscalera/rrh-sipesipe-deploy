"""Unicidad lógica de marcaciones (funcionario+segundo / dispositivo+usuario+segundo)."""
from alembic import op
import sqlalchemy as sa

revision = '0014_biometric_logical_dedup'
down_revision = '0013_export_format'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE UNIQUE INDEX uq_biometric_records_employee_second
        ON biometric_records (funcionario_id_external, timestamp)
        WHERE funcionario_id_external IS NOT NULL
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_biometric_records_device_user_second
        ON biometric_records (device_id, biometric_user_id, timestamp)
        WHERE funcionario_id_external IS NULL
    """)


def downgrade():
    op.execute('DROP INDEX IF EXISTS uq_biometric_records_device_user_second')
    op.execute('DROP INDEX IF EXISTS uq_biometric_records_employee_second')