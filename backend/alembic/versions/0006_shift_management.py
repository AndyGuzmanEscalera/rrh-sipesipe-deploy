"""Add entry tolerances and audit history to RRHH work shifts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0006_shift_management'
down_revision = '0005_special_schedule_tolerances'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('work_shift_segments', sa.Column('entry_tolerance', sa.Integer()))
    op.add_column('work_shift_segments', sa.Column('schedule_name', sa.String(200)))
    op.create_check_constraint('ck_shift_segment_entry_tolerance', 'work_shift_segments',
                               'entry_tolerance BETWEEN 0 AND 1440')
    op.create_table(
        'work_shift_audits',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('shift_id', sa.Uuid(), sa.ForeignKey('work_shifts.id'), nullable=False),
        sa.Column('actor_user_id_external', sa.Uuid(), nullable=False),
        sa.Column('action', sa.String(20), nullable=False),
        sa.Column('detail', JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_work_shift_audits_shift_id', 'work_shift_audits', ['shift_id'])

    op.create_table(
        'employee_shift_assignment_audits',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('funcionario_id_external', sa.Uuid(), nullable=False),
        sa.Column('actor_user_id_external', sa.Uuid(), nullable=False),
        sa.Column('detail', JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_employee_shift_assignment_audits_employee',
                    'employee_shift_assignment_audits', ['funcionario_id_external'])


def downgrade():
    op.drop_table('employee_shift_assignment_audits')
    op.drop_table('work_shift_audits')
    op.drop_constraint('ck_shift_segment_entry_tolerance', 'work_shift_segments', type_='check')
    op.drop_column('work_shift_segments', 'schedule_name')
    op.drop_column('work_shift_segments', 'entry_tolerance')
