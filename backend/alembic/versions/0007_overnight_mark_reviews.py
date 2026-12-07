"""Store midnight offsets and append-only corrections to attendance evidence."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0007_overnight_mark_reviews'
down_revision = '0006_shift_management'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('work_shift_segments', sa.Column('starts_next_day', sa.Boolean(),
                  nullable=False, server_default=sa.false()))
    op.create_table(
        'attendance_mark_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Uuid(), nullable=False),
        sa.Column('shift_id', sa.Uuid(), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('decisions', JSONB(), nullable=False),
        sa.Column('reason', sa.String(300), nullable=False),
        sa.Column('actor_user_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_attendance_mark_reviews_scope', 'attendance_mark_reviews',
                    ['employee_id', 'shift_id', 'day', 'id'])


def downgrade():
    op.drop_table('attendance_mark_reviews')
    op.drop_column('work_shift_segments', 'starts_next_day')
