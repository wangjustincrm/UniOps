"""notes.notes_category_note

Revision ID: n0001_category_note
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = "n0001_category_note"
down_revision = None
branch_labels = ("notes",)
depends_on = None

KINDS = "('user', 'service', 'system', 'anonymous')"


def upgrade() -> None:
    op.create_table(
        "notes_category_note",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("created_by_kind", sa.String(16, collation="C"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.String(64, collation="C"), nullable=True),
        sa.Column("updated_by_kind", sa.String(16, collation="C"), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notes_category_note")),
        sa.CheckConstraint(f"created_by_kind IN {KINDS}", name=op.f("ck_notes_category_note_created_by_kind")),
        sa.CheckConstraint(f"updated_by_kind IS NULL OR updated_by_kind IN {KINDS}",
                           name=op.f("ck_notes_category_note_updated_by_kind")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_notes_category_note_version_positive")),
        schema="notes",
    )
    op.create_index("uq_notes_category_note_category_id", "notes_category_note", ["category_id"], unique=True,
                    schema="notes")


def downgrade() -> None:
    op.drop_index("uq_notes_category_note_category_id", table_name="notes_category_note", schema="notes")
    op.drop_table("notes_category_note", schema="notes")
