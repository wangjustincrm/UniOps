"""Round 20: HSE's paper confined space (HSE-CS001) and group LOTO
(ENG-F600.01 / ENG-F601.01) permits.

The flat boxes of each paper go in `ehs_permits.details` (JSONB); the rows the
paper repeats get tables of their own: the confined space entrants log (one
row per entry and exit), the LOTO isolation points, and the LOTO authorized
worker sign on/off. A gas reading carries the paper's Place and initials; a
signature records whose session it was put down on (shared tablet).

★ HSE: a group LOTO "can run a week" — the LOTO type's limit goes from 12
hours to 168. Put back on downgrade only where it still reads 168.

Revision ID: 20261130_0114
Revises: 20261117_0113
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20261130_0114"
down_revision = "20261117_0113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ehs_permits", sa.Column("details", JSONB, nullable=False,
                                           server_default=sa.text("'{}'::jsonb")))
    op.add_column("ehs_permits", sa.Column("document_no", sa.String(30), nullable=True))
    op.add_column("ehs_permits", sa.Column("master_permit_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("ehs_permits_master_permit_id_fkey", "ehs_permits", "ehs_permits",
                          ["master_permit_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_ehs_permits_document_no", "ehs_permits", ["document_no"])
    op.create_index("ix_ehs_permits_master_permit_id", "ehs_permits", ["master_permit_id"])

    op.add_column("ehs_permit_gas_readings", sa.Column("place", sa.String(20), nullable=True))
    op.add_column("ehs_permit_gas_readings", sa.Column("initials", sa.String(10), nullable=True))

    op.add_column("ehs_permit_signatures", sa.Column("recorded_by", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("ehs_permit_signatures_recorded_by_fkey", "ehs_permit_signatures",
                          "users", ["recorded_by"], ["id"], ondelete="SET NULL")
    op.add_column("ehs_permit_signatures",
                  sa.Column("recorded_by_name", sa.String(255), nullable=True))

    op.create_table(
        "ehs_permit_entries",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("permit_id", UUID(as_uuid=True),
                  sa.ForeignKey("ehs_permits.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("person_name", sa.String(255), nullable=False),
        sa.Column("lock_applied", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("time_in", sa.DateTime(timezone=True), nullable=False),
        sa.Column("time_out", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_by_name", sa.String(255), nullable=True),
        sa.Column("out_recorded_by_name", sa.String(255), nullable=True),
    )
    op.create_index("ix_ehs_permit_entries_permit_id", "ehs_permit_entries", ["permit_id"])

    op.create_table(
        "ehs_permit_loto_points",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("permit_id", UUID(as_uuid=True),
                  sa.ForeignKey("ehs_permits.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("device", sa.String(200), nullable=False),
        sa.Column("isolation_position", sa.String(100), nullable=True),
        sa.Column("lock_no", sa.String(40), nullable=True),
        sa.Column("completed_initials", sa.String(10), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by_name", sa.String(255), nullable=True),
        sa.Column("verified_initials", sa.String(10), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by_name", sa.String(255), nullable=True),
        sa.Column("removed_initials", sa.String(10), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_by_name", sa.String(255), nullable=True),
    )
    op.create_index("ix_ehs_permit_loto_points_permit_id", "ehs_permit_loto_points", ["permit_id"])

    op.create_table(
        "ehs_permit_loto_workers",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("permit_id", UUID(as_uuid=True),
                  sa.ForeignKey("ehs_permits.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("person_name", sa.String(255), nullable=False),
        sa.Column("sign_on_signature", sa.Text, nullable=False),
        sa.Column("signed_on_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lock_no", sa.String(40), nullable=True),
        sa.Column("verified_initials", sa.String(10), nullable=False),
        sa.Column("sign_off_signature", sa.Text, nullable=True),
        sa.Column("signed_off_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_by_name", sa.String(255), nullable=True),
    )
    op.create_index("ix_ehs_permit_loto_workers_permit_id", "ehs_permit_loto_workers", ["permit_id"])

    op.execute("UPDATE ehs_permit_types SET max_duration_hours = 168 WHERE code = 'LOTO'")


def downgrade() -> None:
    op.execute("UPDATE ehs_permit_types SET max_duration_hours = 12 "
               "WHERE code = 'LOTO' AND max_duration_hours = 168")
    op.drop_index("ix_ehs_permit_loto_workers_permit_id", table_name="ehs_permit_loto_workers")
    op.drop_table("ehs_permit_loto_workers")
    op.drop_index("ix_ehs_permit_loto_points_permit_id", table_name="ehs_permit_loto_points")
    op.drop_table("ehs_permit_loto_points")
    op.drop_index("ix_ehs_permit_entries_permit_id", table_name="ehs_permit_entries")
    op.drop_table("ehs_permit_entries")
    op.drop_column("ehs_permit_signatures", "recorded_by_name")
    op.drop_constraint("ehs_permit_signatures_recorded_by_fkey", "ehs_permit_signatures",
                       type_="foreignkey")
    op.drop_column("ehs_permit_signatures", "recorded_by")
    op.drop_column("ehs_permit_gas_readings", "initials")
    op.drop_column("ehs_permit_gas_readings", "place")
    op.drop_index("ix_ehs_permits_master_permit_id", table_name="ehs_permits")
    op.drop_index("ix_ehs_permits_document_no", table_name="ehs_permits")
    op.drop_constraint("ehs_permits_master_permit_id_fkey", "ehs_permits", type_="foreignkey")
    op.drop_column("ehs_permits", "master_permit_id")
    op.drop_column("ehs_permits", "document_no")
    op.drop_column("ehs_permits", "details")
