"""provider01_tables: the identity provider's tables as create_all made them on 2026-12-18 (phase-2 plan gap 1).

The first revision of the provider chain (version table alembic_version_provider), run after the base chain and only
where the provider is hosted. The downgrade refuses, changing nothing, while any of these tables holds a row.

Revision id "provider01_tables" is 17 characters (limit 32).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from uniops_base.migrations.ops import refuse_if_rows

revision = 'provider01_tables'
down_revision = None
branch_labels = None
depends_on = None

TABLES = (
    'identity_credentials', 'identity_provider_challenges', 'identity_provider_code_sends',
    'identity_provider_codes', 'identity_provider_failures', 'identity_provider_keys', 'identity_provider_locks',
    'identity_provider_logouts', 'identity_provider_password_links', 'identity_provider_password_steps',
    'identity_provider_session_clients', 'identity_provider_sessions', 'identity_provider_tokens',
    'identity_provider_unlocks',
)


def upgrade() -> None:
    op.create_table('identity_provider_failures',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('key', sa.String(length=100), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_identity_provider_failures_key_at', 'identity_provider_failures', ['key', 'at'], unique=False)
    op.create_table('identity_provider_keys',
    sa.Column('kid', sa.String(length=64), nullable=False),
    sa.Column('public_jwk', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('private_enc', sa.LargeBinary(), nullable=True),
    sa.Column('signs_from', sa.DateTime(timezone=True), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.Column('dropped_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('kid')
    )
    op.create_table('identity_provider_logouts',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('sid', sa.String(length=64), nullable=False),
    sa.Column('client_id', sa.String(length=100), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('cause', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('next_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tries', sa.Integer(), nullable=False),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('gave_up_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.String(length=200), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_identity_provider_logouts_due', 'identity_provider_logouts', ['next_at'], unique=False, postgresql_where=sa.text('delivered_at IS NULL AND gave_up_at IS NULL'))
    op.create_table('identity_credentials',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('password_hash', sa.String(length=100), nullable=False),
    sa.Column('must_change', sa.Boolean(), nullable=False),
    sa.Column('changed_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('user_id')
    )
    op.create_table('identity_provider_challenges',
    sa.Column('id_hash', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('client_id', sa.String(length=100), nullable=False),
    sa.Column('authorize', sa.String(length=4000), nullable=False),
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tries', sa.Integer(), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id_hash')
    )
    op.create_index(op.f('ix_identity_provider_challenges_user_id'), 'identity_provider_challenges', ['user_id'], unique=False)
    op.create_table('identity_provider_code_sends',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_identity_provider_code_sends_user_at', 'identity_provider_code_sends', ['user_id', 'at'], unique=False)
    op.create_table('identity_provider_codes',
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('client_id', sa.String(length=100), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('sid', sa.String(length=64), nullable=False),
    sa.Column('redirect_uri', sa.String(length=2000), nullable=False),
    sa.Column('scope', sa.String(length=500), nullable=False),
    sa.Column('nonce', sa.String(length=500), nullable=False),
    sa.Column('code_challenge', sa.String(length=128), nullable=False),
    sa.Column('code_challenge_method', sa.String(length=10), nullable=False),
    sa.Column('auth_time', sa.DateTime(timezone=True), nullable=False),
    sa.Column('amr', postgresql.ARRAY(sa.String(length=20)), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reused_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('code_hash')
    )
    op.create_table('identity_provider_locks',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('key', sa.String(length=100), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('locked_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('until', sa.DateTime(timezone=True), nullable=False),
    sa.Column('unlocked_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_identity_provider_locks_key', 'identity_provider_locks', ['key', 'until'], unique=False)
    op.create_index(op.f('ix_identity_provider_locks_user_id'), 'identity_provider_locks', ['user_id'], unique=False)
    op.create_table('identity_provider_password_links',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_cause', sa.String(length=16), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('token_hash')
    )
    op.create_index(op.f('ix_identity_provider_password_links_user_id'), 'identity_provider_password_links', ['user_id'], unique=False)
    op.create_table('identity_provider_password_steps',
    sa.Column('id_hash', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('client_id', sa.String(length=100), nullable=False),
    sa.Column('authorize', sa.String(length=4000), nullable=False),
    sa.Column('amr', postgresql.ARRAY(sa.String(length=20)), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id_hash')
    )
    op.create_table('identity_provider_session_clients',
    sa.Column('sid', sa.String(length=64), nullable=False),
    sa.Column('client_id', sa.String(length=100), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('first_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('sid', 'client_id')
    )
    op.create_table('identity_provider_sessions',
    sa.Column('id_hash', sa.String(length=64), nullable=False),
    sa.Column('sid', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('auth_time', sa.DateTime(timezone=True), nullable=False),
    sa.Column('amr', postgresql.ARRAY(sa.String(length=20)), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('idle_expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('absolute_expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('user_agent', sa.String(length=512), nullable=True),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('end_cause', sa.String(length=32), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('id_hash'),
    sa.UniqueConstraint('sid')
    )
    op.create_index('ix_identity_provider_sessions_live', 'identity_provider_sessions', ['user_id'], unique=False, postgresql_where=sa.text('ended_at IS NULL'))
    op.create_table('identity_provider_tokens',
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('client_id', sa.String(length=100), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('scope', sa.String(length=500), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['identity_users.user_id'], ),
    sa.PrimaryKeyConstraint('token_hash')
    )
    op.create_index(op.f('ix_identity_provider_tokens_code_hash'), 'identity_provider_tokens', ['code_hash'], unique=False)
    op.create_table('identity_provider_unlocks',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=False),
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
    op.create_index(op.f('ix_identity_provider_unlocks_user_id'), 'identity_provider_unlocks', ['user_id'], unique=False)


def downgrade() -> None:
    refuse_if_rows(TABLES)
    op.drop_index(op.f('ix_identity_provider_unlocks_user_id'), table_name='identity_provider_unlocks')
    op.drop_table('identity_provider_unlocks')
    op.drop_index(op.f('ix_identity_provider_tokens_code_hash'), table_name='identity_provider_tokens')
    op.drop_table('identity_provider_tokens')
    op.drop_index('ix_identity_provider_sessions_live', table_name='identity_provider_sessions', postgresql_where=sa.text('ended_at IS NULL'))
    op.drop_table('identity_provider_sessions')
    op.drop_table('identity_provider_session_clients')
    op.drop_table('identity_provider_password_steps')
    op.drop_index(op.f('ix_identity_provider_password_links_user_id'), table_name='identity_provider_password_links')
    op.drop_table('identity_provider_password_links')
    op.drop_index(op.f('ix_identity_provider_locks_user_id'), table_name='identity_provider_locks')
    op.drop_index('ix_identity_provider_locks_key', table_name='identity_provider_locks')
    op.drop_table('identity_provider_locks')
    op.drop_table('identity_provider_codes')
    op.drop_index('ix_identity_provider_code_sends_user_at', table_name='identity_provider_code_sends')
    op.drop_table('identity_provider_code_sends')
    op.drop_index(op.f('ix_identity_provider_challenges_user_id'), table_name='identity_provider_challenges')
    op.drop_table('identity_provider_challenges')
    op.drop_table('identity_credentials')
    op.drop_index('ix_identity_provider_logouts_due', table_name='identity_provider_logouts', postgresql_where=sa.text('delivered_at IS NULL AND gave_up_at IS NULL'))
    op.drop_table('identity_provider_logouts')
    op.drop_table('identity_provider_keys')
    op.drop_index('ix_identity_provider_failures_key_at', table_name='identity_provider_failures')
    op.drop_table('identity_provider_failures')
