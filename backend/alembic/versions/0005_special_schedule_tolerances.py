"""add institutional schedule tolerances

Revision ID: 0005_special_schedule_tolerances
Revises: 0004_record_activations
"""
from alembic import op
import sqlalchemy as sa

revision = '0005_special_schedule_tolerances'
down_revision = '0004_record_activations'
branch_labels = None
depends_on = None


def upgrade():
    for name in ('entry_tolerance', 'exit_tolerance', 'second_entry_tolerance', 'second_exit_tolerance'):
        op.add_column('attendance_special_schedules', sa.Column(name, sa.Integer(), nullable=True))
        op.create_check_constraint(f'ck_attendance_special_schedules_{name}_range',
                                   'attendance_special_schedules', f'{name} BETWEEN 0 AND 1440')


def downgrade():
    for name in ('second_exit_tolerance', 'second_entry_tolerance', 'exit_tolerance', 'entry_tolerance'):
        op.drop_constraint(f'ck_attendance_special_schedules_{name}_range',
                           'attendance_special_schedules', type_='check')
        op.drop_column('attendance_special_schedules', name)
