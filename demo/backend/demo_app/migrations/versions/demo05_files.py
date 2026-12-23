"""demo05_files: the file register, its links and the run log (docs/design/file-register.md §3, §8;
demo_app/files.py). The run log is append-only (its own triggers and break-glass function, prefix demo_run_log).

Only adds tables: nothing else is changed. The downgrade refuses, changing nothing, while any of them holds a row.
Chained after demo04_connections.

Revision id "demo05_files" is 12 characters (limit 32).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from uniops_base import append_only
from uniops_base.migrations.ops import refuse_if_rows


revision = 'demo05_files'
down_revision = 'demo04_connections'
branch_labels = None
depends_on = None

TABLES = ('demo_run_log', 'demo_file_links', 'demo_files')
IN_STATUSES = "('PENDING', 'PROCESSING', 'PROCESSED', 'FAILED', 'SKIPPED', 'DUPLICATE')"
OUT_STATUSES = "('READY', 'SENDING', 'SENT', 'FAILED', 'SUPPRESSED', 'REPLACED', 'CANCELLED')"


def upgrade() -> None:
    op.create_table('demo_files',
    sa.Column('direction', sa.String(length=3), nullable=False),
    sa.Column('origin', sa.String(length=20), nullable=False),
    sa.Column('connection_id', sa.Integer(), nullable=True),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('remote_name', sa.Text(), nullable=True),
    sa.Column('size', sa.Integer(), nullable=True),
    sa.Column('remote_mtime', sa.DateTime(timezone=True), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('content', sa.LargeBinary(), nullable=True),
    sa.Column('has_content', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('replaced_by_id', sa.Integer(), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("direction IN ('IN', 'OUT')", name='ck_demo_files_direction'),
    sa.CheckConstraint(f"(direction = 'IN' AND status IN {IN_STATUSES}) OR (direction = 'OUT' AND status IN "
                       f"{OUT_STATUSES})", name='ck_demo_files_status'),
    sa.CheckConstraint("(content IS NOT NULL) = has_content AND (has_content OR status IN ('DUPLICATE', 'SKIPPED', "
                       "'FAILED'))", name='ck_demo_files_content'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_demo_files_connection_id'), 'demo_files', ['connection_id'], unique=False)
    op.create_index('ix_demo_files_created_at', 'demo_files', ['created_at'], unique=False)
    op.create_index('uq_demo_files_sha256', 'demo_files', ['sha256'], unique=True,
                    postgresql_where=sa.text('content IS NOT NULL'))
    op.create_index('uq_demo_files_remote_file', 'demo_files', ['connection_id', 'remote_name', 'size', 'remote_mtime'],
                    unique=True, postgresql_where=sa.text("direction = 'IN'"))
    op.create_table('demo_file_links',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('record_type', sa.String(length=80), nullable=False),
    sa.Column('record_key', sa.String(length=80), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('file_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['file_id'], ['demo_files.id']),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('file_id', 'record_type', 'record_key', name='uq_demo_file_links')
    )
    op.create_index(op.f('ix_demo_file_links_file_id'), 'demo_file_links', ['file_id'], unique=False)
    op.create_table('demo_run_log',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=True),
    sa.Column('level', sa.String(length=10), nullable=False),
    sa.Column('step', sa.String(length=40), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('context', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('audit_log_id', sa.UUID(), nullable=True),
    sa.Column('connection_id', sa.Integer(), nullable=True),
    sa.Column('record_type', sa.String(length=80), nullable=True),
    sa.Column('record_key', sa.String(length=80), nullable=True),
    sa.Column('file_id', sa.Integer(), nullable=True),
    sa.CheckConstraint("level IN ('ERROR', 'WARNING', 'INFO')", name='ck_demo_run_log_level'),
    sa.ForeignKeyConstraint(['file_id'], ['demo_files.id']),
    sa.PrimaryKeyConstraint('id')
    )
    for c in ('at', 'run_id', 'audit_log_id', 'connection_id', 'file_id'):
        op.create_index(op.f(f'ix_demo_run_log_{c}'), 'demo_run_log', [c], unique=False)
    for statement in append_only.statements("demo_run_log", ["demo_run_log"], "demo_audit_logs"):
        op.execute(statement)


def downgrade() -> None:
    refuse_if_rows(TABLES)
    op.drop_table('demo_run_log')  # its triggers go with it
    op.execute("DROP FUNCTION IF EXISTS demo_run_log_refuse_change() CASCADE")
    op.execute("DROP FUNCTION IF EXISTS demo_run_log_break_glass(text, text)")
    op.drop_table('demo_file_links')
    op.drop_table('demo_files')
