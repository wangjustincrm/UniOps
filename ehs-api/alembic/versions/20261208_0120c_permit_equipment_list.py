"""Round 23: several pieces of equipment on one work permit.

★ HSE, round 22 c22-other: "on the loto permit, add a way to add multiple
pieces of equipment."

* equipment_items — the machines named, in order, [{id, label}], each an entry
  of the equipment register, its label snapshotted as the hazards are.
* equipment_id stays and is kept in step with the first machine, so reports by
  equipment and this downgrade still read.

Upgrade moves each permit's single machine into the list. Downgrade keeps the
first machine of the list in equipment_id (when it is still in the register)
and drops the list.

Revision ID: 20261208_0120c
Revises: 20261204_0119c
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261208_0120c"
down_revision = "20261204_0119c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ehs_permits",
                  sa.Column("equipment_items", postgresql.JSONB(), nullable=False,
                            server_default="[]"))
    op.execute("""
        update ehs_permits p
           set equipment_items = jsonb_build_array(jsonb_build_object(
                   'id', e.id::text,
                   'label', case when e.asset_no is not null and e.asset_no <> ''
                                 then e.asset_no || ' — ' || e.name else e.name end))
          from ehs_equipment e
         where e.id = p.equipment_id
    """)


def downgrade() -> None:
    op.execute("""
        update ehs_permits p
           set equipment_id = (p.equipment_items -> 0 ->> 'id')::uuid
         where jsonb_array_length(p.equipment_items) > 0
           and exists (select 1 from ehs_equipment e
                        where e.id::text = p.equipment_items -> 0 ->> 'id')
    """)
    op.drop_column("ehs_permits", "equipment_items")
