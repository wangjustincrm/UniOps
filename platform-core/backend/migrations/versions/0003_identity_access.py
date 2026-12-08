"""identity and access: user, external_identity, user_session, login_state, permission, role, user_role,
role_permission (schema platform)

Revision ID: 0003_identity_access
Revises: 0002_platform_schema
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_identity_access"
down_revision = "0002_platform_schema"
branch_labels = None
depends_on = None

S = "platform"
KINDS = "('user', 'service', 'system', 'anonymous')"
C64 = sa.String(64, collation="C")
C16 = sa.String(16, collation="C")
TS = sa.DateTime(timezone=True)


def _by(prefix: str, table: str, *, required: bool = False) -> list:
    """<prefix>_by, <prefix>_by_kind and the kind CHECK (MIXIN_SCHEMA v1)."""
    check = f"{prefix}_by_kind IN {KINDS}" if required else f"{prefix}_by_kind IS NULL OR {prefix}_by_kind IN {KINDS}"
    return [sa.Column(f"{prefix}_by", C64, nullable=True),
            sa.Column(f"{prefix}_by_kind", C16, nullable=not required),
            sa.CheckConstraint(check, name=op.f(f"ck_{table}_{prefix}_by_kind"))]


def _audited(table: str) -> list:
    return [sa.Column("created_at", TS, nullable=False), *_by("created", table, required=True),
            sa.Column("updated_at", TS, nullable=True), *_by("updated", table)]


def _deactivatable(table: str) -> list:
    return [sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("deactivated_at", TS, nullable=True), *_by("deactivated", table),
            sa.CheckConstraint("(active AND deactivated_at IS NULL) OR (NOT active AND deactivated_at IS NOT NULL)",
                               name=op.f(f"ck_{table}_deactivation"))]


def _revocable(table: str) -> list:
    return [sa.Column("revoked_at", TS, nullable=True), *_by("revoked", table)]


def _fk(table: str, col: str, target: str, target_col: str = "id") -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([col], [f"{S}.{target}.{target_col}"], ondelete="RESTRICT",
                                   name=op.f(f"fk_{table}_{col}_{target}"))


def upgrade() -> None:
    op.create_table(
        "user",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("email", sa.String(320), nullable=True),
        sa.Column("anonymised_at", TS, nullable=True),
        sa.Column("anonymised_by", C64, nullable=True),
        sa.Column("anonymised_by_kind", C16, nullable=True),
        *_audited("user"),
        sa.Column("deleted_at", TS, nullable=True), *_by("deleted", "user"),
        *_deactivatable("user"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user")),
        sa.CheckConstraint("anonymised_at IS NULL OR deleted_at IS NOT NULL", name=op.f("ck_user_anonymised")),
        sa.CheckConstraint(f"anonymised_by_kind IS NULL OR anonymised_by_kind IN {KINDS}",
                           name=op.f("ck_user_anonymised_by_kind")),
        schema=S,
    )
    op.create_table(
        "external_identity",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("issuer", sa.String(500, collation="C"), nullable=False),
        sa.Column("subject", sa.String(255, collation="C"), nullable=False),
        *_audited("external_identity"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_identity")),
        _fk("external_identity", "user_id", "user"),
        sa.UniqueConstraint("issuer", "subject", name=op.f("uq_external_identity_issuer_subject")),
        schema=S,
    )
    op.create_index(op.f("ix_external_identity_user_id"), "external_identity", ["user_id"], schema=S)
    op.create_table(
        "user_session",
        sa.Column("id_hash", C64, nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("last_seen_at", TS, nullable=False),
        sa.Column("idle_expires_at", TS, nullable=False),
        sa.Column("absolute_expires_at", TS, nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("csrf_hash", C64, nullable=False),
        sa.Column("revoked_at", TS, nullable=True),
        sa.Column("revoked_reason", sa.String(32, collation="C"), nullable=True),
        sa.PrimaryKeyConstraint("id_hash", name=op.f("pk_user_session")),
        _fk("user_session", "user_id", "user"),
        schema=S,
    )
    op.create_index(op.f("ix_user_session_user_id"), "user_session", ["user_id"], schema=S)
    op.create_table(
        "login_state",
        sa.Column("id_hash", C64, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("state", C64, nullable=False),
        sa.Column("nonce", C64, nullable=False),
        sa.Column("code_verifier", sa.String(128, collation="C"), nullable=False),
        sa.Column("return_to", sa.String(2000), nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("used_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id_hash", name=op.f("pk_login_state")),
        schema=S,
    )
    op.create_table(
        "permission",
        sa.Column("key", sa.String(100, collation="C"), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("label_key", sa.String(200, collation="C"), nullable=False),
        sa.Column("group_key", sa.String(100, collation="C"), nullable=False),
        sa.Column("parent_key", sa.String(100, collation="C"), nullable=True),
        sa.Column("privileged", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_permission")),
        schema=S,
    )
    op.create_table(
        "role",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("key", C64, nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("system", sa.Boolean(), server_default=sa.false(), nullable=False),
        *_audited("role"),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *_deactivatable("role"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_role")),
        sa.CheckConstraint("key ~ '^[A-Za-z0-9_.:-]+$'", name=op.f("ck_role_key_pattern")),
        sa.CheckConstraint("key IS NFC NORMALIZED", name=op.f("ck_role_key_nfc")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_role_version_positive")),
        schema=S,
    )
    op.create_index("uq_role_key", "role", ["key"], unique=True, schema=S, postgresql_where=sa.text("active"))
    op.create_table(
        "user_role",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        *_audited("user_role"),
        *_revocable("user_role"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_role")),
        _fk("user_role", "user_id", "user"),
        _fk("user_role", "role_id", "role"),
        schema=S,
    )
    op.create_index(op.f("ix_user_role_user_id"), "user_role", ["user_id"], schema=S)
    op.create_index(op.f("ix_user_role_role_id"), "user_role", ["role_id"], schema=S)
    op.create_index("uq_user_role_live", "user_role", ["user_id", "role_id"], unique=True, schema=S,
                    postgresql_where=sa.text("revoked_at IS NULL"))
    op.create_table(
        "role_permission",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("permission_key", sa.String(100, collation="C"), nullable=False),
        *_audited("role_permission"),
        *_revocable("role_permission"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_role_permission")),
        _fk("role_permission", "role_id", "role"),
        _fk("role_permission", "permission_key", "permission", "key"),
        schema=S,
    )
    op.create_index(op.f("ix_role_permission_role_id"), "role_permission", ["role_id"], schema=S)
    op.create_index(op.f("ix_role_permission_permission_key"), "role_permission", ["permission_key"], schema=S)
    op.create_index("uq_role_permission_live", "role_permission", ["role_id", "permission_key"], unique=True,
                    schema=S, postgresql_where=sa.text("revoked_at IS NULL"))


def downgrade() -> None:
    for table in ("role_permission", "user_role", "role", "permission", "login_state", "user_session",
                  "external_identity", "user"):
        op.drop_table(table, schema=S)
