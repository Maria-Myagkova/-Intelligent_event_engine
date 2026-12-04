"""Initial extraction workspace."""
from alembic import op
import sqlalchemy as sa

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('documents',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('title', sa.String(250), nullable=False),
        sa.Column('source_id', sa.String(100), nullable=False),
        sa.Column('external_id', sa.String(250)), sa.Column('source_version', sa.String(100)),
        sa.Column('source_url', sa.Text()), sa.Column('published_at', sa.DateTime(timezone=True)),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('content_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('raw_path', sa.Text()), sa.Column('text', sa.Text(), nullable=False),
        sa.Column('status', sa.String(30), nullable=False), sa.Column('error', sa.Text()),
        sa.Column('attempts', sa.Integer(), nullable=False), sa.Column('lease_token', sa.String(36)),
        sa.Column('lease_until', sa.DateTime(timezone=True)), sa.Column('processing_meta', sa.JSON(), nullable=False))
    op.create_index('ix_documents_status', 'documents', ['status'])
    op.create_table('event_candidates',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('document_id', sa.String(36), sa.ForeignKey('documents.id'), nullable=False),
        sa.Column('event_type', sa.String(50), nullable=False), sa.Column('inn', sa.String(12)),
        sa.Column('company_name', sa.String(500), nullable=False), sa.Column('modality', sa.String(30), nullable=False),
        sa.Column('verification', sa.String(30), nullable=False), sa.Column('entity_resolution', sa.String(30), nullable=False),
        sa.Column('facts', sa.JSON(), nullable=False), sa.Column('evidence', sa.JSON(), nullable=False),
        sa.Column('issues', sa.JSON(), nullable=False), sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False))
    for field in ['document_id', 'event_type', 'inn']:
        op.create_index('ix_event_candidates_' + field, 'event_candidates', [field])


def downgrade():
    op.drop_table('event_candidates')
    op.drop_table('documents')
