"""Round 21: the JHSC "Under Maintenance review" state is retired.

★ HSE, UAT 20 TC-08: "remove the 'under maintenance review' status. when a
supervisor review the recommendation, change the state to being reviewed."

The state is the entry with code `maintenance_review` on HSE's list Settings →
Lists → JHSC recommendation status, whatever HSE has called it since (on the
dev system: "Under Review"). It is retired, as Settings retires an entry
(is_active = false), so it is no longer offered; the workflow no longer moves
anything into it (crud.jhsc.opened). A recommendation still in it is moved to
`new_request` ("Being reviewed", in HSE's wording of the day): that is the
state its review is in under the new rule.

Codes only, never labels: HSE renames these entries.

Downgrade offers the entry again; recommendations moved stay where they are.

Revision ID: 20261202_0116
Revises: 20261130_0115
"""
import sqlalchemy as sa
from alembic import op

revision = "20261202_0116"
down_revision = "20261130_0115"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    target = conn.execute(sa.text("""
        select id, label from ehs_vocabulary_items
        where vocabulary_code = 'jhsc_rec_status' and code = 'new_request'""")).first()
    moved = 0
    if target is not None:
        moved = conn.execute(sa.text("""
            update ehs_jhsc_recommendations r
               set status_item_id = :to_id, status_label = :to_label
              from ehs_vocabulary_items v
             where v.id = r.status_item_id
               and v.vocabulary_code = 'jhsc_rec_status' and v.code = 'maintenance_review'
        """), {"to_id": target[0], "to_label": target[1]}).rowcount
    retired = conn.execute(sa.text("""
        update ehs_vocabulary_items set is_active = false
        where vocabulary_code = 'jhsc_rec_status' and code = 'maintenance_review'
          and is_active""")).rowcount
    print(f"jhsc_rec_status maintenance_review: {'retired' if retired else 'not active'}; "
          f"{moved} recommendations moved to new_request")


def downgrade() -> None:
    op.get_bind().execute(sa.text("""
        update ehs_vocabulary_items set is_active = true
        where vocabulary_code = 'jhsc_rec_status' and code = 'maintenance_review'"""))
