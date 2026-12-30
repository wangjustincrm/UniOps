"""expense_number_counters: claim numbers are never issued twice (ISS-0328)

Claim numbers were MAX(existing) + 1 per prefix (EXP-YYYYMMDD-, MIL-, TRV-,
CFM_<code>-, TRA-), so deleting the newest claim of the day in Portal Data
Maintenance (or a TRA on its own page) handed its number to the next claim:
EXP-20261204-0004 went to two claims on 2026-12-04. OA.md: claim numbers are
never reused. crud._numbering.next_number_never_reused keeps the highest value
issued per prefix here.

Seeded for every claim prefix with the highest number found in the claims
themselves and in Data Maintenance's delete log (admin_audit_log, entity
expense_claim), so numbers deleted before today stay retired as well. (TRA
deletes on the Travel Applications page were not logged; those numbers are
retired from the next claim of that day on.)

New table + seed rows only; no existing row is changed.

Revision ID: 0015_expense_number_counters
Revises: 0014_attachment_line_source
"""
import sqlalchemy as sa
from alembic import op

revision = "0015_expense_number_counters"
down_revision = "0014_attachment_line_source"
branch_labels = None
depends_on = None

_NUMBER = r"^([A-Z][A-Z0-9_]*-[0-9]{8}-)([0-9]+)$"


def upgrade() -> None:
    op.create_table(
        "expense_number_counters",
        sa.Column("prefix", sa.String(60), primary_key=True),
        sa.Column("last_value", sa.Integer(), nullable=False),
    )
    bind = op.get_bind()
    sources = ["SELECT claim_number AS ref FROM expense_claims"]
    if bind.execute(sa.text("SELECT to_regclass('admin_audit_log')")).scalar() is not None:
        sources.append(
            "SELECT record_number FROM admin_audit_log WHERE entity = 'expense_claim'"
        )
    bind.execute(sa.text(f"""
        INSERT INTO expense_number_counters (prefix, last_value)
        SELECT substring(ref FROM :pat), max(substring(ref FROM :seq)::int)
          FROM ({' UNION ALL '.join(sources)}) refs
         WHERE ref ~ :num
         GROUP BY 1
    """), {
        "pat": r"^([A-Z][A-Z0-9_]*-[0-9]{8}-)[0-9]+$",
        "seq": r"^[A-Z][A-Z0-9_]*-[0-9]{8}-([0-9]+)$",
        "num": _NUMBER,
    })


def downgrade() -> None:
    op.drop_table("expense_number_counters")
