"""Supervisors schedule course sessions (UAT 22).

Kirk, round 21: "allow supervisors the ability to create course sessions."
Scheduling a session was ehs.training.write, which also creates and edits
courses, training records, quizzes and certificates — HSE's and the
coordinator's. This is a narrower key for that one act, so a supervisor can
put a session on the calendar without being able to change the catalogue or
anybody's record. The session is then run as before: its roster, marking and
material belong to whoever is named to run it.

Granted by role code, as 0028 is — not "every active role", which would skip a
role retired at the time and reach roles that should not have it.

Revision ID: 0030_ehs_training_session
Revises: 0029_ehs_statutory_record
"""
from alembic import op

revision = "0030_ehs_training_session"
down_revision = "0029_ehs_statutory_record"
branch_labels = None
depends_on = None

_KEY = "ehs.training.session"
_ROLES = ("ehs_manager", "ehs_coordinator", "area_supervisor", "supervisor")


def upgrade() -> None:
    op.execute("INSERT INTO permission_defs(key,module,label,sort) VALUES "
               f"('{_KEY}','ehs','Schedule Course Sessions',332) "
               "ON CONFLICT (key) DO NOTHING")
    roles = ",".join(f"'{r}'" for r in _ROLES)
    op.execute("INSERT INTO role_permissions(role_code,permission_key) "
               f"SELECT code, '{_KEY}' FROM role_defs WHERE code IN ({roles}) "
               "ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute(f"DELETE FROM role_permissions WHERE permission_key = '{_KEY}'")
    op.execute(f"DELETE FROM permission_defs WHERE key = '{_KEY}'")
