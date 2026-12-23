"""demo04_connections: connections (docs/design/connections.md §3, §8; demo_app/connections.py), every scheduled
job's runs, and the demo's runtime settings (automatic runs paused).

Only adds tables: nothing else is changed. The downgrade refuses, changing nothing, while any of them holds a row.
Chained after demo03_tasks.

Revision id "demo04_connections" is 18 characters (limit 32).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from uniops_base.migrations.ops import refuse_if_rows


revision = 'demo04_connections'
down_revision = 'demo03_tasks'
branch_labels = None
depends_on = None

TABLES = ('demo_connections', 'demo_job_runs', 'demo_settings')


def _audited() -> list[sa.Column]:
    return [
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_by', sa.UUID(), nullable=True),
        sa.Column('updated_by_name', sa.String(length=255), nullable=True),
        sa.Column('created_by', sa.UUID(), nullable=True),
        sa.Column('created_by_name', sa.String(length=255), nullable=False),
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    op.create_table('demo_connections',
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('host', sa.String(length=255), nullable=True),
    sa.Column('port', sa.Integer(), nullable=True),
    sa.Column('username', sa.String(length=120), nullable=True),
    sa.Column('secret_name', sa.String(length=120), nullable=True),
    sa.Column('schedule_minutes', sa.Integer(), server_default='15', nullable=False),
    sa.Column('schedule_paused', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('active_from', sa.Time(), nullable=True),
    sa.Column('active_to', sa.Time(), nullable=True),
    sa.Column('active_days', sa.String(length=40), nullable=True),
    sa.Column('auth_failed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('auth_failed_reason', sa.String(length=300), nullable=True),
    sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_run_status', sa.String(length=10), nullable=True),
    sa.Column('last_run_summary', sa.String(length=300), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('host_key', sa.Text(), nullable=True),
    sa.Column('can_read', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('can_write', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('inbound_folder', sa.String(length=255), nullable=True),
    sa.Column('outbound_folder', sa.String(length=255), nullable=True),
    sa.Column('processed_folder', sa.String(length=255), nullable=True),
    sa.Column('error_folder', sa.String(length=255), nullable=True),
    sa.Column('after_read', sa.String(length=10), server_default='leave', nullable=False),
    sa.Column('stable_seconds', sa.Integer(), server_default='0', nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    *_audited(),
    sa.CheckConstraint('schedule_minutes BETWEEN 1 AND 1440', name='ck_demo_connections_minutes'),
    sa.CheckConstraint('(active_from IS NULL) = (active_to IS NULL)', name='ck_demo_connections_window'),
    sa.CheckConstraint('port IS NULL OR port BETWEEN 1 AND 65535', name='ck_demo_connections_port'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_index(op.f('ix_demo_connections_kind'), 'demo_connections', ['kind'], unique=False)
    op.create_table('demo_job_runs',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('job', sa.String(length=40), nullable=False),
    sa.Column('trigger', sa.String(length=10), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('scope', sa.String(length=60), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_demo_job_runs_job'), 'demo_job_runs', ['job'], unique=False)
    op.create_index(op.f('ix_demo_job_runs_scope'), 'demo_job_runs', ['scope'], unique=False)
    op.create_index(op.f('ix_demo_job_runs_status'), 'demo_job_runs', ['status'], unique=False)
    op.create_table('demo_settings',
    sa.Column('key', sa.String(length=100), nullable=False),
    sa.Column('value', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    *_audited(),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('key')
    )


def downgrade() -> None:
    refuse_if_rows(TABLES)
    op.drop_table('demo_settings')
    op.drop_index(op.f('ix_demo_job_runs_status'), table_name='demo_job_runs')
    op.drop_index(op.f('ix_demo_job_runs_scope'), table_name='demo_job_runs')
    op.drop_index(op.f('ix_demo_job_runs_job'), table_name='demo_job_runs')
    op.drop_table('demo_job_runs')
    op.drop_index(op.f('ix_demo_connections_kind'), table_name='demo_connections')
    op.drop_table('demo_connections')
