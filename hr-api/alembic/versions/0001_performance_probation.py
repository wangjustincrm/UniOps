"""HR module, Performance Review P1 slice 1: forms, settings, reviews, rounds,
notes, activity log, signed scans. Seeds HR's four forms as version 1.

docs/prd/PERFORMANCE-REVIEW.md; docs/design/HR-MODULE-DESIGN.md §4.
"""
import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001_performance_probation"
down_revision = None
branch_labels = None
depends_on = None

_NOW = sa.func.now()


def _ts():
    return [sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False)]


def upgrade() -> None:
    op.create_table(
        "hr_forms",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("definition", JSONB, nullable=False),
        sa.Column("is_current", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_by", UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.UniqueConstraint("code", "version"),
    )
    op.create_index("uq_hr_forms_one_current", "hr_forms", ["code"], unique=True,
                    postgresql_where=sa.text("is_current"))
    op.create_table(
        "hr_settings",
        sa.Column("key", sa.String(60), primary_key=True),
        sa.Column("value", JSONB),
        sa.Column("updated_by", UUID(as_uuid=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
    )
    op.create_table(
        "hr_reviews",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("number", sa.String(20), nullable=False, unique=True),
        sa.Column("type", sa.String(15), nullable=False, index=True),
        sa.Column("reason", sa.String(15)),
        sa.Column("form_id", UUID(as_uuid=True), sa.ForeignKey("hr_forms.id"), nullable=False),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("employee_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("employee_number", sa.String(6), nullable=False),
        sa.Column("employee_name", sa.String(255), nullable=False),
        sa.Column("job_title", sa.String(255)),
        sa.Column("department_id", UUID(as_uuid=True), index=True),
        sa.Column("department_name", sa.String(255)),
        sa.Column("hire_date", sa.Date),
        sa.Column("reviewer_employee_id", UUID(as_uuid=True)),
        sa.Column("reviewer_user_id", UUID(as_uuid=True), index=True),
        sa.Column("reviewer_name", sa.String(255)),
        sa.Column("reviewer_title", sa.String(255)),
        sa.Column("dept_manager_employee_id", UUID(as_uuid=True)),
        sa.Column("dept_manager_user_id", UUID(as_uuid=True), index=True),
        sa.Column("entered_by_hr", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(20), nullable=False, server_default="open", index=True),
        sa.Column("outcome", sa.String(20)),
        sa.Column("outcome_note", sa.Text),
        sa.Column("extended_to", sa.Date),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("withdrawn_reason", sa.Text),
        sa.Column("created_by", UUID(as_uuid=True)),
        *_ts(),
    )
    op.create_table(
        "hr_review_rounds",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("review_id", UUID(as_uuid=True), sa.ForeignKey("hr_reviews.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("key", sa.String(10)),
        sa.Column("label", sa.String(40), nullable=False),
        sa.Column("due_date", sa.Date, nullable=False),
        sa.Column("stage", sa.String(20), nullable=False, server_default="waiting", index=True),
        sa.Column("answers", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("submitted_by", UUID(as_uuid=True)),
        sa.Column("meeting_date", sa.Date),
        sa.Column("shared_at", sa.DateTime(timezone=True)),
        sa.Column("ack_mode", sa.String(10)),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("acknowledged_by", UUID(as_uuid=True)),
        sa.Column("employee_comments", sa.Text),
        sa.Column("disagree", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("signed_on", sa.Date),
        sa.Column("refused", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("witness", sa.String(255)),
        sa.Column("closed_how", sa.String(20)),
        *_ts(),
        sa.UniqueConstraint("review_id", "seq"),
    )
    op.create_table(
        "hr_review_notes",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("review_id", UUID(as_uuid=True), sa.ForeignKey("hr_reviews.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("author_user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("author_name", sa.String(255), nullable=False),
        sa.Column("shared", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
    )
    op.create_table(
        "hr_review_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("review_id", UUID(as_uuid=True), sa.ForeignKey("hr_reviews.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("round_seq", sa.Integer),
        sa.Column("actor_user_id", UUID(as_uuid=True)),
        sa.Column("actor_name", sa.String(255)),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("detail", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False, index=True),
    )
    op.create_table(
        "hr_review_files",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("review_id", UUID(as_uuid=True), sa.ForeignKey("hr_reviews.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("round_seq", sa.Integer, nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size", sa.Integer, nullable=False),
        sa.Column("data", sa.LargeBinary, nullable=False),
        sa.Column("uploaded_by", UUID(as_uuid=True), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
    )

    # HR's four forms, version 1 (PRD §13.1), and the default settings (PR-CFG-08).
    # Frozen copy of HR's forms as received (never edited): later changes to
    # app/forms/builtin.py must not change what a new database is seeded with.
    import json
    from pathlib import Path
    BUILTIN = json.loads((Path(__file__).parent / "hr_forms_v1.json").read_text(encoding="utf-8"))
    forms = sa.table("hr_forms", sa.column("id", UUID(as_uuid=True)), sa.column("code", sa.String),
                     sa.column("version", sa.Integer), sa.column("definition", JSONB),
                     sa.column("is_current", sa.Boolean))
    op.bulk_insert(forms, [{"id": uuid.uuid4(), "code": code, "version": 1, "definition": d, "is_current": True}
                           for code, d in BUILTIN.items()])
    settings = sa.table("hr_settings", sa.column("key", sa.String), sa.column("value", JSONB))
    op.bulk_insert(settings, [
        {"key": "no_review_titles", "value": ["Lead Hand"]},
        {"key": "reminder_days", "value": 3},
        {"key": "ack_grace_days", "value": 10},
    ])


def downgrade() -> None:
    for table in ("hr_review_files", "hr_review_events", "hr_review_notes", "hr_review_rounds",
                  "hr_reviews", "hr_settings"):
        op.drop_table(table)
    op.drop_index("uq_hr_forms_one_current", table_name="hr_forms")
    op.drop_table("hr_forms")
