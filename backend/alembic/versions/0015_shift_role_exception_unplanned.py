"""Día sin planificación en excepciones de rol de turno."""

import sqlalchemy as sa
from alembic import op

revision = '0015_shift_role_unplanned'
down_revision = '0014_shift_role_campaigns'


def upgrade():
    op.add_column(
        'shift_role_member_exceptions',
        sa.Column('is_unplanned', sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_column('shift_role_member_exceptions', 'is_unplanned')