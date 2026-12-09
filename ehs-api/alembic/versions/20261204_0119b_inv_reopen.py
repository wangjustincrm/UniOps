"""Round 22: the investigation's reopenings, and its two new states.

★ HSE, round 21 c21-clock: "the clock should track when an investigation is
started and when it is completed by pressing the save and sign button. if the
investigation is opened again before it is marked HSE reviewed, track that
time also and add the total time together. investigations that are reopened
should also have that information added to the incidents history log."

* ehs_incidents.investigation_reopenings — one entry per reopening of a
  signed investigation: {at, by, by_name, signed_at, counted}.

★ And c21-other: "when a worker clicks on the 'start the investigation'
button, change the state to under investigation and when the investigation
has the save and sign button pressed, change the state to investigation
completed." Incidents still open are brought into line: a signed
investigation is `investigated` (shown as Investigation completed), one started and not signed is
under_investigation. Downgrade puts investigated back to
under_investigation, the state it had before.

Revision ID: 20261204_0119b
Revises: 20261202_0118
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261204_0119b"
down_revision = "20261202_0118"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ehs_incidents", sa.Column(
        "investigation_reopenings", postgresql.JSONB(), nullable=False,
        server_default=sa.text("'[]'::jsonb")))
    op.execute("""
        update ehs_incidents i set status = 'investigated'
         where i.status in ('submitted', 'under_investigation', 'pending_closure')
           and exists (select 1 from ehs_incident_investigations v
                        where v.incident_id = i.id and v.completed_at is not null)""")
    op.execute("""
        update ehs_incidents i set status = 'under_investigation'
         where i.status = 'submitted'
           and (i.investigation_started_at is not null
                or exists (select 1 from ehs_incident_investigations v where v.incident_id = i.id))""")


def downgrade() -> None:
    op.execute("update ehs_incidents set status = 'under_investigation'"
                " where status = 'investigated'")
    op.drop_column("ehs_incidents", "investigation_reopenings")
