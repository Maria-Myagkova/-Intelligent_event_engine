"""Keep the extraction retry deadline across worker restarts."""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('documents', sa.Column('retry_at', sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column('documents', 'retry_at')
