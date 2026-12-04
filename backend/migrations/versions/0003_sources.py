"""Add public-source records, registry releases and tax snapshots."""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'source_states',
        sa.Column('source_id', sa.String(40), primary_key=True),
        sa.Column('checkpoint', sa.JSON, nullable=False),
        sa.Column('coverage', sa.JSON, nullable=False),
        sa.Column('last_attempt_at', sa.DateTime(timezone=True)),
        sa.Column('last_success_at', sa.DateTime(timezone=True)),
        sa.Column('next_run_at', sa.DateTime(timezone=True)),
        sa.Column('error', sa.Text),
        sa.Column('failures', sa.Integer, nullable=False),
    )
    op.create_table(
        'source_records',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('source_id', sa.String(40), nullable=False),
        sa.Column('external_id', sa.String(250), nullable=False),
        sa.Column('revision', sa.Integer, nullable=False),
        sa.Column('source_version', sa.String(64), nullable=False),
        sa.Column('kind', sa.String(50), nullable=False),
        sa.Column('inn', sa.String(12)),
        sa.Column('title', sa.String(250), nullable=False),
        sa.Column('text', sa.Text, nullable=False),
        sa.Column('source_url', sa.Text, nullable=False),
        sa.Column('fetch_url', sa.Text, nullable=False),
        sa.Column('mime_type', sa.String(120), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True)),
        sa.Column('source_as_of', sa.Date),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('initial_snapshot', sa.Boolean, nullable=False),
        sa.Column('facts', sa.JSON, nullable=False),
        sa.Column('raw', sa.JSON, nullable=False),
        sa.Column('document_id', sa.String(36), sa.ForeignKey('documents.id')),
        sa.UniqueConstraint('source_id', 'external_id', 'revision'),
    )
    op.create_index('ix_source_records_feed', 'source_records', ['source_id', 'observed_at', 'id'])
    op.create_index('ix_source_records_inn', 'source_records', ['inn'])
    op.create_index('ix_source_records_kind', 'source_records', ['kind'])
    op.create_table(
        'registry_releases',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('as_of', sa.Date, nullable=False),
        sa.Column('source_url', sa.Text, nullable=False),
        sa.Column('schema_url', sa.Text, nullable=False),
        sa.Column('fingerprint', sa.String(64), nullable=False, unique=True),
        sa.Column('files_read', sa.Integer, nullable=False),
        sa.Column('files_total', sa.Integer, nullable=False),
        sa.Column('companies_read', sa.Integer, nullable=False),
        sa.Column('imported_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_registry_releases_as_of', 'registry_releases', ['as_of'])
    op.create_table(
        'registry_companies',
        sa.Column('release_id', sa.String(36), sa.ForeignKey('registry_releases.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('inn', sa.String(12), primary_key=True),
        sa.Column('name', sa.Text, nullable=False),
        sa.Column('name_key', sa.Text, nullable=False),
        sa.Column('ogrn', sa.String(15), nullable=False),
        sa.Column('entity_type', sa.String(30), nullable=False),
        sa.Column('region_code', sa.String(3)),
        sa.Column('okved_main', sa.String(20)),
        sa.Column('okved_reported', sa.String(20)),
        sa.Column('okved_additional', sa.JSON, nullable=False),
        sa.Column('category', sa.String(12), nullable=False),
        sa.Column('included_on', sa.Date),
        sa.Column('xml_file', sa.Text, nullable=False),
        sa.Column('record_id', sa.Text, nullable=False),
    )
    op.create_index('ix_registry_companies_lookup', 'registry_companies', ['release_id', 'name_key', 'region_code'])
    op.create_table(
        'debt_releases',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('as_of', sa.Date, nullable=False),
        sa.Column('published_on', sa.Date, nullable=False),
        sa.Column('source_url', sa.Text, nullable=False),
        sa.Column('schema_url', sa.Text, nullable=False),
        sa.Column('fingerprint', sa.String(64), nullable=False, unique=True),
        sa.Column('records_read', sa.Integer, nullable=False),
    )
    op.create_index('ix_debt_releases_as_of', 'debt_releases', ['as_of'])
    op.create_table(
        'debt_balances',
        sa.Column('release_id', sa.String(36), sa.ForeignKey('debt_releases.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('inn', sa.String(12), primary_key=True),
        sa.Column('company_name', sa.Text, nullable=False),
        sa.Column('total_kopecks', sa.BigInteger, nullable=False),
        sa.Column('xml_file', sa.Text, nullable=False),
        sa.Column('record_id', sa.Text, nullable=False),
    )


def downgrade():
    for table in ('debt_balances', 'debt_releases', 'registry_companies', 'registry_releases', 'source_records', 'source_states'):
        op.drop_table(table)
