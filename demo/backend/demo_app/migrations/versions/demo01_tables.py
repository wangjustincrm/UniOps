"""demo01_tables: the demo's tables as create_all made them on 2026-12-18, with the append-only triggers of its audit
tables (audit-log note §3.2, installed by seed.create_tables before the chains) (phase-2 plan gap 1).

The first revision of the demo chain (version table alembic_version_demo), run after the base's and the provider's.
The downgrade refuses, changing nothing, while any of these tables holds a row.

Revision id "demo01_tables" is 13 characters (limit 32).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from uniops_base import append_only
from uniops_base.migrations.ops import refuse_if_rows

revision = 'demo01_tables'
down_revision = None
branch_labels = None
depends_on = None

APPEND_ONLY = ("demo_audit", "demo_audit_logs", "demo_audit_log_actions", "demo_security_log")  # demo_app.db.APPEND_ONLY on 2026-12-18

TABLES = (
    'contact_companies', 'contact_regions', 'contacts', 'demo_audit', 'demo_audit_log_actions', 'demo_audit_logs',
    'demo_security_log', 'demo_table_settings', 'demo_user_views',
)


def upgrade() -> None:
    op.create_table('contact_regions',
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('path', sa.String(length=1000), nullable=False),
    sa.Column('depth', sa.Integer(), nullable=False),
    sa.Column('parent_id', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['parent_id'], ['contact_regions.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_contact_regions_parent_id'), 'contact_regions', ['parent_id'], unique=False)
    op.create_index('ix_contact_regions_path', 'contact_regions', ['path'], unique=False, postgresql_ops={'path': 'text_pattern_ops'})
    op.create_table('demo_audit',
    sa.Column('audit_log_id', sa.UUID(), nullable=True),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('user_name', sa.String(length=255), nullable=False),
    sa.Column('action', sa.String(length=20), nullable=False),
    sa.Column('entity', sa.String(length=100), nullable=False),
    sa.Column('entity_id', sa.String(length=100), nullable=True),
    sa.Column('before', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('after', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('impersonator_user_id', sa.UUID(), nullable=True),
    sa.Column('impersonator_name', sa.String(length=255), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_demo_audit_audit_log_id'), 'demo_audit', ['audit_log_id'], unique=False)
    op.create_index('ix_demo_audit_entity', 'demo_audit', ['entity', 'entity_id', 'at'], unique=False)
    op.create_table('demo_audit_logs',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('name', sa.Text(), nullable=True),
    sa.Column('application_name', sa.String(length=40), nullable=True),
    sa.Column('correlation_id', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('user_name', sa.String(length=255), nullable=True),
    sa.Column('impersonator_user_id', sa.UUID(), nullable=True),
    sa.Column('impersonator_name', sa.String(length=255), nullable=True),
    sa.Column('role', sa.String(length=60), nullable=True),
    sa.Column('client_ip', sa.String(length=64), nullable=True),
    sa.Column('network_zones', postgresql.ARRAY(sa.String(length=50)), nullable=True),
    sa.Column('browser_info', sa.Text(), nullable=True),
    sa.Column('http_method', sa.String(length=10), nullable=True),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('route', sa.String(length=255), nullable=True),
    sa.Column('http_status', sa.Integer(), nullable=True),
    sa.Column('execution_time', sa.DateTime(timezone=True), nullable=False),
    sa.Column('execution_duration_ms', sa.Integer(), nullable=True),
    sa.Column('error_code', sa.String(length=80), nullable=True),
    sa.Column('exceptions', sa.Text(), nullable=True),
    sa.Column('comments', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('entity_changes', sa.Integer(), nullable=False),
    sa.Column('extra', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_demo_audit_logs_correlation_id'), 'demo_audit_logs', ['correlation_id'], unique=False)
    op.create_index('ix_demo_audit_logs_time', 'demo_audit_logs', ['execution_time'], unique=False)
    op.create_table('demo_security_log',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('level', sa.String(length=10), nullable=False),
    sa.Column('action', sa.String(length=50), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('user_name', sa.String(length=255), nullable=True),
    sa.Column('role', sa.String(length=255), nullable=True),
    sa.Column('permission', sa.String(length=200), nullable=True),
    sa.Column('route', sa.String(length=500), nullable=True),
    sa.Column('correlation_id', sa.String(length=64), nullable=True),
    sa.Column('client_ip', sa.String(length=64), nullable=True),
    sa.Column('detail', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_demo_security_log_action'), 'demo_security_log', ['action'], unique=False)
    op.create_index(op.f('ix_demo_security_log_at'), 'demo_security_log', ['at'], unique=False)
    op.create_table('demo_table_settings',
    sa.Column('resource', sa.String(length=100), nullable=False),
    sa.Column('doc', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_demo_table_settings_resource', 'demo_table_settings', ['resource'], unique=True)
    op.create_table('demo_user_views',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('resource', sa.String(length=100), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('state', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('is_default', sa.Boolean(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_demo_user_views_default', 'demo_user_views', ['user_id', 'resource'], unique=True, postgresql_where=sa.text('is_default'))
    op.create_index('uq_demo_user_views_name', 'demo_user_views', ['user_id', 'resource', sa.text('lower(name)')], unique=True)
    op.create_table('contact_companies',
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('region_id', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['region_id'], ['contact_regions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_index(op.f('ix_contact_companies_region_id'), 'contact_companies', ['region_id'], unique=False)
    op.create_table('demo_audit_log_actions',
    sa.Column('audit_log_id', sa.UUID(), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('service_name', sa.String(length=255), nullable=False),
    sa.Column('method_name', sa.String(length=128), nullable=False),
    sa.Column('parameters', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('execution_time', sa.DateTime(timezone=True), nullable=False),
    sa.Column('execution_duration_ms', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['audit_log_id'], ['demo_audit_logs.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_demo_audit_log_actions_audit_log_id'), 'demo_audit_log_actions', ['audit_log_id'], unique=False)
    op.create_table('contacts',
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('phone', sa.String(length=50), nullable=True),
    sa.Column('company', sa.String(length=255), nullable=True),
    sa.Column('city', sa.String(length=100), nullable=True),
    sa.Column('owner_id', sa.UUID(), nullable=True),
    sa.Column('org_unit_id', sa.Integer(), nullable=True),
    sa.Column('company_id', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.ForeignKeyConstraint(['company_id'], ['contact_companies.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_index('ix_contacts_active', 'contacts', ['active'], unique=False)
    op.create_index(op.f('ix_contacts_city'), 'contacts', ['city'], unique=False)
    op.create_index(op.f('ix_contacts_company_id'), 'contacts', ['company_id'], unique=False)
    op.create_index('ix_contacts_created_at', 'contacts', ['created_at'], unique=False)
    op.create_index(op.f('ix_contacts_org_unit_id'), 'contacts', ['org_unit_id'], unique=False)
    op.create_index(op.f('ix_contacts_owner_id'), 'contacts', ['owner_id'], unique=False)

    for statement in append_only.statements("demo", APPEND_ONLY, "demo_audit_logs"):
        op.execute(statement)

def downgrade() -> None:
    refuse_if_rows(TABLES)
    op.execute("DROP FUNCTION IF EXISTS demo_break_glass(text, text)")
    op.drop_index(op.f('ix_contacts_owner_id'), table_name='contacts')
    op.drop_index(op.f('ix_contacts_org_unit_id'), table_name='contacts')
    op.drop_index('ix_contacts_created_at', table_name='contacts')
    op.drop_index(op.f('ix_contacts_company_id'), table_name='contacts')
    op.drop_index(op.f('ix_contacts_city'), table_name='contacts')
    op.drop_index('ix_contacts_active', table_name='contacts')
    op.drop_table('contacts')
    op.drop_index(op.f('ix_demo_audit_log_actions_audit_log_id'), table_name='demo_audit_log_actions')
    op.drop_table('demo_audit_log_actions')
    op.drop_index(op.f('ix_contact_companies_region_id'), table_name='contact_companies')
    op.drop_table('contact_companies')
    op.drop_index('uq_demo_user_views_name', table_name='demo_user_views')
    op.drop_index('uq_demo_user_views_default', table_name='demo_user_views', postgresql_where=sa.text('is_default'))
    op.drop_table('demo_user_views')
    op.drop_index('uq_demo_table_settings_resource', table_name='demo_table_settings')
    op.drop_table('demo_table_settings')
    op.drop_index(op.f('ix_demo_security_log_at'), table_name='demo_security_log')
    op.drop_index(op.f('ix_demo_security_log_action'), table_name='demo_security_log')
    op.drop_table('demo_security_log')
    op.drop_index('ix_demo_audit_logs_time', table_name='demo_audit_logs')
    op.drop_index(op.f('ix_demo_audit_logs_correlation_id'), table_name='demo_audit_logs')
    op.drop_table('demo_audit_logs')
    op.drop_index('ix_demo_audit_entity', table_name='demo_audit')
    op.drop_index(op.f('ix_demo_audit_audit_log_id'), table_name='demo_audit')
    op.drop_table('demo_audit')
    op.drop_index('ix_contact_regions_path', table_name='contact_regions', postgresql_ops={'path': 'text_pattern_ops'})
    op.drop_index(op.f('ix_contact_regions_parent_id'), table_name='contact_regions')
    op.drop_table('contact_regions')
    op.execute("DROP FUNCTION IF EXISTS demo_refuse_change()")
