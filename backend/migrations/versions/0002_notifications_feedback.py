"""Processing notifications and feedback; candidates remain unverified."""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('event_feedback', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('event_id', sa.String(36), nullable=False), sa.Column('category', sa.String(40), nullable=False),
        sa.Column('comment', sa.Text(), nullable=False), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_event_feedback_event_id', 'event_feedback', ['event_id'])
    op.create_table('notifications', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('document_id', sa.String(36), sa.ForeignKey('documents.id'), nullable=False),
        sa.Column('kind', sa.String(40), nullable=False), sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('state', sa.String(20), nullable=False), sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('delivered_at', sa.DateTime(timezone=True)), sa.Column('read_at', sa.DateTime(timezone=True)))
    op.create_index('ix_notifications_document_id', 'notifications', ['document_id'])
    op.create_index('ix_notifications_state', 'notifications', ['state'])
    op.create_table('webhook_receipts', sa.Column('notification_id', sa.String(36), primary_key=True),
        sa.Column('payload', sa.JSON(), nullable=False), sa.Column('received_at', sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table('webhook_receipts'); op.drop_table('notifications'); op.drop_table('event_feedback')
