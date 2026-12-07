"""One active photo sync per device."""
from alembic import op
import sqlalchemy as sa

revision = '0011_photo_sync_active'
down_revision = '0010_exit_auth_papeleta'
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        'uq_sync_photo_active',
        'biometric_syncs',
        ['device_id'],
        unique=True,
        postgresql_where=sa.text("source_file_name = '__photo_sync__' AND status IN ('queued','running')"),
    )


def downgrade():
    op.drop_index('uq_sync_photo_active', table_name='biometric_syncs')