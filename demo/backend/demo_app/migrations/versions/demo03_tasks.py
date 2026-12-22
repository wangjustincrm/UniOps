"""demo03_tasks: the task table (docs/design/tasks.md §2, §7; demo_app/tasks.py), one open task per problem (the
partial unique index on `problem` where the state is open).

Only adds a table: nothing else is changed. The downgrade refuses, changing nothing, while the table holds a row.
Chained after demo02_contact_status; base-demo-ag's notification revision, whichever lands second, is rebased onto
the other.

Revision id "demo03_tasks" is 12 characters (limit 32).
"""
from alembic import op
import sqlalchemy as sa

from uniops_base.migrations.ops import refuse_if_rows


revision = 'demo03_tasks'
down_revision = 'demo02_contact_status'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('demo_tasks',
    sa.Column('kind', sa.String(length=120), nullable=False),
    sa.Column('record_type', sa.String(length=100), nullable=False),
    sa.Column('record_id', sa.String(length=100), nullable=False),
    sa.Column('problem', sa.String(length=250), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('assignee_user_id', sa.UUID(), nullable=True),
    sa.Column('assignee_role_id', sa.Integer(), nullable=True),
    sa.Column('state', sa.String(length=12), server_default='open', nullable=False),
    sa.Column('due_on', sa.Date(), nullable=True),
    sa.Column('priority', sa.String(length=10), server_default='normal', nullable=False),
    sa.Column('rule_id', sa.Integer(), nullable=True),
    sa.Column('rule_step', sa.String(length=40), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('closed_by', sa.UUID(), nullable=True),
    sa.Column('closed_by_name', sa.String(length=255), nullable=True),
    sa.Column('close_reason', sa.String(length=300), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.CheckConstraint("state IN ('open', 'done', 'dismissed')", name='ck_demo_tasks_state'),
    sa.CheckConstraint('(assignee_user_id IS NULL) <> (assignee_role_id IS NULL)', name='ck_demo_tasks_one_assignee'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_demo_tasks_assignee_role_id'), 'demo_tasks', ['assignee_role_id'], unique=False)
    op.create_index(op.f('ix_demo_tasks_assignee_user_id'), 'demo_tasks', ['assignee_user_id'], unique=False)
    op.create_index(op.f('ix_demo_tasks_due_on'), 'demo_tasks', ['due_on'], unique=False)
    op.create_index(op.f('ix_demo_tasks_kind'), 'demo_tasks', ['kind'], unique=False)
    op.create_index(op.f('ix_demo_tasks_priority'), 'demo_tasks', ['priority'], unique=False)
    op.create_index(op.f('ix_demo_tasks_problem'), 'demo_tasks', ['problem'], unique=False)
    op.create_index(op.f('ix_demo_tasks_record_type'), 'demo_tasks', ['record_type'], unique=False)
    op.create_index(op.f('ix_demo_tasks_state'), 'demo_tasks', ['state'], unique=False)
    op.create_index('uq_demo_tasks_open_problem', 'demo_tasks', ['problem'], unique=True, postgresql_where=sa.text("state = 'open'"))


def downgrade() -> None:
    refuse_if_rows(('demo_tasks',))
    op.drop_index('uq_demo_tasks_open_problem', table_name='demo_tasks', postgresql_where=sa.text("state = 'open'"))
    op.drop_index(op.f('ix_demo_tasks_state'), table_name='demo_tasks')
    op.drop_index(op.f('ix_demo_tasks_record_type'), table_name='demo_tasks')
    op.drop_index(op.f('ix_demo_tasks_problem'), table_name='demo_tasks')
    op.drop_index(op.f('ix_demo_tasks_priority'), table_name='demo_tasks')
    op.drop_index(op.f('ix_demo_tasks_kind'), table_name='demo_tasks')
    op.drop_index(op.f('ix_demo_tasks_due_on'), table_name='demo_tasks')
    op.drop_index(op.f('ix_demo_tasks_assignee_user_id'), table_name='demo_tasks')
    op.drop_index(op.f('ix_demo_tasks_assignee_role_id'), table_name='demo_tasks')
    op.drop_table('demo_tasks')
