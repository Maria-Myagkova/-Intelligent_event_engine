"""Persist the evidence and eligibility of automatically collected text events."""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'radar_assessments',
        sa.Column('event_id', sa.String(36), sa.ForeignKey('event_candidates.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('lane', sa.String(12), nullable=False),
        sa.Column('inn', sa.String(12)),
        sa.Column('identity', sa.JSON(), nullable=False),
        sa.Column('issues', sa.JSON(), nullable=False),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
    )
    for column in ('lane', 'inn', 'checked_at'):
        op.create_index('ix_radar_assessments_' + column, 'radar_assessments', [column])


def downgrade():
    op.drop_table('radar_assessments')
