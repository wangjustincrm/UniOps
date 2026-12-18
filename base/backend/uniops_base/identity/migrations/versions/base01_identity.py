"""base01_identity: the base's identity tables as create_all made them on 2026-12-18 (phase-2 plan gap 1).

The first revision of the base chain (version table alembic_version_base): a database made before the chains is
adopted against it (uniops_base.migrations.runner), not recreated. The provider's tables are its own chain
(provider01_tables). The downgrade refuses, changing nothing, while any of these tables holds a row.

Revision id "base01_identity" is 15 characters (limit 32).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from uniops_base.migrations.ops import refuse_if_rows

revision = 'base01_identity'
down_revision = None
branch_labels = None
depends_on = None

TABLES = (
    'identity_data_rule_opt_ins', 'identity_data_rules', 'identity_external_identities', 'identity_field_access',
    'identity_impersonations', 'identity_login_states', 'identity_logout_tokens_seen',
    'identity_org_unit_attributes', 'identity_org_unit_managers', 'identity_org_unit_members',
    'identity_org_unit_roles', 'identity_org_units', 'identity_role_permissions', 'identity_roles',
    'identity_session_revocations', 'identity_sessions', 'identity_user_permissions', 'identity_user_roles',
    'identity_users',
)


def upgrade() -> None:
    op.create_table('identity_data_rule_opt_ins',
    sa.Column('record_type', sa.String(length=100), nullable=False),
    sa.Column('opted_in_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('roles_seeded', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('record_type')
    )
    op.create_table('identity_impersonations',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('actor_user_id', sa.UUID(), nullable=False),
    sa.Column('actor_name', sa.String(length=255), nullable=False),
    sa.Column('target_user_id', sa.UUID(), nullable=False),
    sa.Column('target_name', sa.String(length=255), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('end_cause', sa.String(length=20), nullable=True),
    sa.Column('correlation_id', sa.String(length=64), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_identity_impersonations_live', 'identity_impersonations', ['actor_user_id'], unique=False, postgresql_where=sa.text('ended_at IS NULL'))
    op.create_index(op.f('ix_identity_impersonations_target_user_id'), 'identity_impersonations', ['target_user_id'], unique=False)
    op.create_table('identity_login_states',
    sa.Column('id_hash', sa.String(length=64), nullable=False),
    sa.Column('state', sa.String(length=64), nullable=False),
    sa.Column('nonce', sa.String(length=64), nullable=False),
    sa.Column('code_verifier', sa.String(length=128), nullable=False),
    sa.Column('return_to', sa.String(length=2000), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id_hash')
    )
    op.create_table('identity_logout_tokens_seen',
    sa.Column('jti_hash', sa.String(length=64), nullable=False),
    sa.Column('until', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('jti_hash')
    )
    op.create_index(op.f('ix_identity_logout_tokens_seen_until'), 'identity_logout_tokens_seen', ['until'], unique=False)
    op.create_table('identity_org_units',
    sa.Column('kind', sa.String(length=40), server_default=sa.text("'unit'"), nullable=False),
    sa.Column('code', sa.String(length=40), nullable=True),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('description', sa.String(length=1000), nullable=True),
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
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.ForeignKeyConstraint(['parent_id'], ['identity_org_units.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code', name='uq_identity_org_units_code')
    )
    op.create_index(op.f('ix_identity_org_units_parent_id'), 'identity_org_units', ['parent_id'], unique=False)
    op.create_index('ix_identity_org_units_path', 'identity_org_units', ['path'], unique=False, postgresql_ops={'path': 'text_pattern_ops'})
    op.create_table('identity_roles',
    sa.Column('key', sa.String(length=100), nullable=False),
    sa.Column('label', sa.String(length=255), nullable=False),
    sa.Column('description', sa.String(length=1000), nullable=True),
    sa.Column('system', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('is_default', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('zone', sa.String(length=50), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('key')
    )
    op.create_table('identity_users',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('login', sa.String(length=100), nullable=False),
    sa.Column('display_name', sa.String(length=255), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('login'),
    sa.UniqueConstraint('user_id')
    )
    op.create_table('identity_data_rules',
    sa.Column('role_ref', sa.Integer(), nullable=True),
    sa.Column('org_unit_ref', sa.Integer(), nullable=True),
    sa.Column('record_type', sa.String(length=100), nullable=False),
    sa.Column('action', sa.String(length=10), nullable=False),
    sa.Column('mode', sa.String(length=12), nullable=False),
    sa.Column('condition', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    sa.Column('zones', postgresql.ARRAY(sa.String(length=50)), nullable=True),
    sa.Column('valid_from', sa.DateTime(timezone=True), nullable=True),
    sa.Column('valid_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('max_rows', sa.Integer(), nullable=True),
    sa.Column('label', sa.String(length=255), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(mode = 'conditions') = (condition IS NOT NULL)", name='ck_identity_data_rules_condition'),
    sa.CheckConstraint("action IN ('read', 'write', 'delete', 'export')", name='ck_identity_data_rules_action'),
    sa.CheckConstraint("mode IN ('all', 'conditions', 'none')", name='ck_identity_data_rules_mode'),
    sa.CheckConstraint('(role_ref IS NULL) <> (org_unit_ref IS NULL)', name='ck_identity_data_rules_one_owner'),
    sa.ForeignKeyConstraint(['org_unit_ref'], ['identity_org_units.id'], ),
    sa.ForeignKeyConstraint(['role_ref'], ['identity_roles.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_identity_data_rules_live_role', 'identity_data_rules', ['role_ref', 'record_type'], unique=False, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_index('ix_identity_data_rules_live_unit', 'identity_data_rules', ['org_unit_ref', 'record_type'], unique=False, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_external_identities',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('issuer', sa.String(length=500), nullable=False),
    sa.Column('subject', sa.String(length=255), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.Column('revoke_reason', sa.String(length=500), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_external_identities_user_id'), 'identity_external_identities', ['user_id'], unique=False)
    op.create_index('uq_identity_external_identities_live', 'identity_external_identities', ['issuer', 'subject'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_field_access',
    sa.Column('role_ref', sa.Integer(), nullable=True),
    sa.Column('org_unit_ref', sa.Integer(), nullable=True),
    sa.Column('record_type', sa.String(length=100), nullable=False),
    sa.Column('field', sa.String(length=100), nullable=False),
    sa.Column('level', sa.String(length=12), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("level IN ('hidden', 'masked', 'read_only', 'editable')", name='ck_identity_field_access_level'),
    sa.CheckConstraint('(role_ref IS NULL) <> (org_unit_ref IS NULL)', name='ck_identity_field_access_one_owner'),
    sa.ForeignKeyConstraint(['org_unit_ref'], ['identity_org_units.id'], ),
    sa.ForeignKeyConstraint(['role_ref'], ['identity_roles.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_identity_field_access_live_role', 'identity_field_access', ['role_ref', 'record_type', 'field'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_index('uq_identity_field_access_live_unit', 'identity_field_access', ['org_unit_ref', 'record_type', 'field'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_org_unit_attributes',
    sa.Column('org_unit_ref', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=50), nullable=False),
    sa.Column('value', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['org_unit_ref'], ['identity_org_units.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_org_unit_attributes_org_unit_ref'), 'identity_org_unit_attributes', ['org_unit_ref'], unique=False)
    op.create_index('uq_identity_org_unit_attributes_live', 'identity_org_unit_attributes', ['org_unit_ref', 'name'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_org_unit_managers',
    sa.Column('org_unit_ref', sa.Integer(), nullable=False),
    sa.Column('user_ref', sa.Integer(), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['org_unit_ref'], ['identity_org_units.id'], ),
    sa.ForeignKeyConstraint(['user_ref'], ['identity_users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_org_unit_managers_org_unit_ref'), 'identity_org_unit_managers', ['org_unit_ref'], unique=False)
    op.create_index(op.f('ix_identity_org_unit_managers_user_ref'), 'identity_org_unit_managers', ['user_ref'], unique=False)
    op.create_index('uq_identity_org_unit_managers_live', 'identity_org_unit_managers', ['org_unit_ref', 'user_ref'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_org_unit_members',
    sa.Column('org_unit_ref', sa.Integer(), nullable=False),
    sa.Column('user_ref', sa.Integer(), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['org_unit_ref'], ['identity_org_units.id'], ),
    sa.ForeignKeyConstraint(['user_ref'], ['identity_users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_org_unit_members_org_unit_ref'), 'identity_org_unit_members', ['org_unit_ref'], unique=False)
    op.create_index(op.f('ix_identity_org_unit_members_user_ref'), 'identity_org_unit_members', ['user_ref'], unique=False)
    op.create_index('uq_identity_org_unit_members_live', 'identity_org_unit_members', ['org_unit_ref', 'user_ref'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_org_unit_roles',
    sa.Column('org_unit_ref', sa.Integer(), nullable=False),
    sa.Column('role_ref', sa.Integer(), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['org_unit_ref'], ['identity_org_units.id'], ),
    sa.ForeignKeyConstraint(['role_ref'], ['identity_roles.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_org_unit_roles_org_unit_ref'), 'identity_org_unit_roles', ['org_unit_ref'], unique=False)
    op.create_index(op.f('ix_identity_org_unit_roles_role_ref'), 'identity_org_unit_roles', ['role_ref'], unique=False)
    op.create_index('uq_identity_org_unit_roles_live', 'identity_org_unit_roles', ['org_unit_ref', 'role_ref'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_role_permissions',
    sa.Column('role_ref', sa.Integer(), nullable=False),
    sa.Column('permission_key', sa.String(length=150), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['role_ref'], ['identity_roles.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_role_permissions_role_ref'), 'identity_role_permissions', ['role_ref'], unique=False)
    op.create_index('uq_identity_role_permissions_live', 'identity_role_permissions', ['role_ref', 'permission_key'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_session_revocations',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=False),
    sa.Column('sessions', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_session_revocations_user_id'), 'identity_session_revocations', ['user_id'], unique=False)
    op.create_table('identity_sessions',
    sa.Column('id_hash', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('csrf_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('idle_expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('absolute_expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('user_agent', sa.String(length=512), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_reason', sa.String(length=32), nullable=True),
    sa.Column('impersonation_id', sa.UUID(), nullable=True),
    sa.Column('idp_sid', sa.String(length=64), nullable=True),
    sa.Column('id_token', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['impersonation_id'], ['identity_impersonations.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id_hash')
    )
    op.create_index(op.f('ix_identity_sessions_idp_sid'), 'identity_sessions', ['idp_sid'], unique=False)
    op.create_index('ix_identity_sessions_live', 'identity_sessions', ['user_id'], unique=False, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_user_permissions',
    sa.Column('user_ref', sa.Integer(), nullable=False),
    sa.Column('permission_key', sa.String(length=150), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_ref'], ['identity_users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_user_permissions_user_ref'), 'identity_user_permissions', ['user_ref'], unique=False)
    op.create_index('uq_identity_user_permissions_live', 'identity_user_permissions', ['user_ref', 'permission_key'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('identity_user_roles',
    sa.Column('user_ref', sa.Integer(), nullable=False),
    sa.Column('role_ref', sa.Integer(), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.UUID(), nullable=True),
    sa.Column('revoked_by_name', sa.String(length=255), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['role_ref'], ['identity_roles.id'], ),
    sa.ForeignKeyConstraint(['user_ref'], ['identity_users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_identity_user_roles_role_ref'), 'identity_user_roles', ['role_ref'], unique=False)
    op.create_index(op.f('ix_identity_user_roles_user_ref'), 'identity_user_roles', ['user_ref'], unique=False)
    op.create_index('uq_identity_user_roles_live', 'identity_user_roles', ['user_ref', 'role_ref'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'))


def downgrade() -> None:
    refuse_if_rows(TABLES)
    op.drop_index('uq_identity_user_roles_live', table_name='identity_user_roles', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_user_roles_user_ref'), table_name='identity_user_roles')
    op.drop_index(op.f('ix_identity_user_roles_role_ref'), table_name='identity_user_roles')
    op.drop_table('identity_user_roles')
    op.drop_index('uq_identity_user_permissions_live', table_name='identity_user_permissions', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_user_permissions_user_ref'), table_name='identity_user_permissions')
    op.drop_table('identity_user_permissions')
    op.drop_index('ix_identity_sessions_live', table_name='identity_sessions', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_sessions_idp_sid'), table_name='identity_sessions')
    op.drop_table('identity_sessions')
    op.drop_index(op.f('ix_identity_session_revocations_user_id'), table_name='identity_session_revocations')
    op.drop_table('identity_session_revocations')
    op.drop_index('uq_identity_role_permissions_live', table_name='identity_role_permissions', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_role_permissions_role_ref'), table_name='identity_role_permissions')
    op.drop_table('identity_role_permissions')
    op.drop_index('uq_identity_org_unit_roles_live', table_name='identity_org_unit_roles', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_org_unit_roles_role_ref'), table_name='identity_org_unit_roles')
    op.drop_index(op.f('ix_identity_org_unit_roles_org_unit_ref'), table_name='identity_org_unit_roles')
    op.drop_table('identity_org_unit_roles')
    op.drop_index('uq_identity_org_unit_members_live', table_name='identity_org_unit_members', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_org_unit_members_user_ref'), table_name='identity_org_unit_members')
    op.drop_index(op.f('ix_identity_org_unit_members_org_unit_ref'), table_name='identity_org_unit_members')
    op.drop_table('identity_org_unit_members')
    op.drop_index('uq_identity_org_unit_managers_live', table_name='identity_org_unit_managers', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_org_unit_managers_user_ref'), table_name='identity_org_unit_managers')
    op.drop_index(op.f('ix_identity_org_unit_managers_org_unit_ref'), table_name='identity_org_unit_managers')
    op.drop_table('identity_org_unit_managers')
    op.drop_index('uq_identity_org_unit_attributes_live', table_name='identity_org_unit_attributes', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_org_unit_attributes_org_unit_ref'), table_name='identity_org_unit_attributes')
    op.drop_table('identity_org_unit_attributes')
    op.drop_index('uq_identity_field_access_live_unit', table_name='identity_field_access', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index('uq_identity_field_access_live_role', table_name='identity_field_access', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_table('identity_field_access')
    op.drop_index('uq_identity_external_identities_live', table_name='identity_external_identities', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_identity_external_identities_user_id'), table_name='identity_external_identities')
    op.drop_table('identity_external_identities')
    op.drop_index('ix_identity_data_rules_live_unit', table_name='identity_data_rules', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index('ix_identity_data_rules_live_role', table_name='identity_data_rules', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_table('identity_data_rules')
    op.drop_table('identity_users')
    op.drop_table('identity_roles')
    op.drop_index('ix_identity_org_units_path', table_name='identity_org_units', postgresql_ops={'path': 'text_pattern_ops'})
    op.drop_index(op.f('ix_identity_org_units_parent_id'), table_name='identity_org_units')
    op.drop_table('identity_org_units')
    op.drop_index(op.f('ix_identity_logout_tokens_seen_until'), table_name='identity_logout_tokens_seen')
    op.drop_table('identity_logout_tokens_seen')
    op.drop_table('identity_login_states')
    op.drop_index(op.f('ix_identity_impersonations_target_user_id'), table_name='identity_impersonations')
    op.drop_index('ix_identity_impersonations_live', table_name='identity_impersonations', postgresql_where=sa.text('ended_at IS NULL'))
    op.drop_table('identity_impersonations')
    op.drop_table('identity_data_rule_opt_ins')
