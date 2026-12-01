"""Activation decisions over individual biometric marks (RAW stays untouched)."""
from alembic import op
import sqlalchemy as sa

revision = '0004_record_activations'
down_revision = '0003_special_schedules'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'attendance_record_activations',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('record_id', sa.String(64), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('reason', sa.String(300), nullable=True),
        sa.Column('decided_by_user_id_external', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('record_id', name='uq_record_activation_record'),
        sa.ForeignKeyConstraint(['record_id'], ['biometric_records.record_id'],
                                name='fk_record_activation_record', ondelete='CASCADE'),
    )
    op.create_index('ix_attendance_record_activations_record_id',
                    'attendance_record_activations', ['record_id'])

    op.create_table(
        'attendance_record_activation_audits',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('record_id', sa.String(64), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('reason', sa.String(300), nullable=True),
        sa.Column('actor_user_id_external', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_attendance_record_activation_audits_record_id',
                    'attendance_record_activation_audits', ['record_id'])


def downgrade():
    op.drop_index('ix_attendance_record_activation_audits_record_id',
                  table_name='attendance_record_activation_audits')
    op.drop_table('attendance_record_activation_audits')
    op.drop_index('ix_attendance_record_activations_record_id',
                  table_name='attendance_record_activations')
    op.drop_table('attendance_record_activations')
