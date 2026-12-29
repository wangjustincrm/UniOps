"""base05_sign_in_code: the e-mailed sign-in code, for everyone or for the people chosen (identity/provider/sign_in_code.py).

- `identity_users.ask_sign_in_code` (boolean, NOT NULL, false): the person is asked for the code when the mode is
  "per user".
- `identity_sign_in_code`: one row (id 1), the company's mode: off / per_user / everyone. The upgrade writes
  "everyone" for every database, new or old: what the code step did before this revision (the server's
  IDENTITY_EMAIL_CODE stays the ceiling), and the base is never weaker by default. "per user" is chosen on purpose.
The downgrade drops both.

Revision id "base05_sign_in_code" is 19 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = 'base05_sign_in_code'
down_revision = 'base04_sealed_hint'
branch_labels = None
depends_on = None

TABLE = 'identity_sign_in_code'


def upgrade() -> None:
    op.add_column('identity_users', sa.Column('ask_sign_in_code', sa.Boolean(), nullable=False,
                                              server_default=sa.text('false')))
    op.create_table(
        TABLE,
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_by_name', sa.String(length=255), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('updated_by_name', sa.String(length=255), nullable=True),
        sa.Column('mode', sa.String(length=20), nullable=False),
        sa.CheckConstraint('id = 1', name='ck_identity_sign_in_code_one_row'),
        sa.CheckConstraint("mode IN ('off', 'per_user', 'everyone')", name='ck_identity_sign_in_code_mode'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.execute(sa.text(f"INSERT INTO {TABLE} (id, created_by_name, mode) VALUES (1, 'SYSTEM', 'everyone')"))


def downgrade() -> None:
    op.drop_table(TABLE)
    op.drop_column('identity_users', 'ask_sign_in_code')
