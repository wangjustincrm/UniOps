"""base04_sealed_hint: the sign-out hint is kept sealed, never as the raw ID token (review #15).

`identity_sessions.id_token` (text, the raw token) is dropped with what it holds; `id_token_sealed` (bytea) takes its
place: AES-GCM with a key from the session cookie, which only the browser holds (identity/sign_in.py `seal_hint`). A
session signed in before this revision has no hint: its next sign-out goes to the provider without one, and the
provider asks "Sign out of UniOps?" once. The downgrade gives the text column back, empty: a sealed hint cannot be
opened without the browser's cookie.

Revision id "base04_sealed_hint" is 18 characters (limit 32).
"""
import sqlalchemy as sa
from alembic import op

revision = 'base04_sealed_hint'
down_revision = 'base03_user_email'
branch_labels = None
depends_on = None

TABLE = 'identity_sessions'


def upgrade() -> None:
    op.drop_column(TABLE, 'id_token')
    op.add_column(TABLE, sa.Column('id_token_sealed', sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    op.drop_column(TABLE, 'id_token_sealed')
    op.add_column(TABLE, sa.Column('id_token', sa.Text(), nullable=True))
