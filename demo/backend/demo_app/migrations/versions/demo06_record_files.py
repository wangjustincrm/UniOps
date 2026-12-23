"""demo06_record_files: a person's files on a record (docs/design/record-files.md §4, §8; demo_app/contacts/models.py
ContactFile). One table for every record type of the demo; contacts take files today.

Only adds a table: nothing else is changed. The downgrade refuses, changing nothing, while it holds a row.
Chained after demo05_files.

Revision id "demo06_record_files" is 19 characters (limit 32).
"""
from alembic import op
import sqlalchemy as sa

from uniops_base.migrations.ops import refuse_if_rows


revision = 'demo06_record_files'
down_revision = 'demo05_files'
branch_labels = None
depends_on = None

TABLES = ('demo_record_files',)


def upgrade() -> None:
    op.create_table('demo_record_files',
    sa.Column('record_type', sa.String(length=80), nullable=False),
    sa.Column('record_key', sa.String(length=80), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('note', sa.String(length=500), nullable=True),
    sa.Column('size', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('media_type', sa.String(length=120), nullable=False),
    sa.Column('content', sa.LargeBinary(), nullable=False),
    sa.Column('removed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('removed_by_id', sa.UUID(), nullable=True),
    sa.Column('removed_by_name', sa.String(length=255), nullable=True),
    sa.Column('remove_reason', sa.String(length=400), nullable=True),
    sa.Column('replaced_by_id', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('updated_by_name', sa.String(length=255), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_by_name', sa.String(length=255), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(removed_at IS NULL AND removed_by_name IS NULL AND remove_reason IS NULL) OR "
                       "(removed_at IS NOT NULL AND removed_by_name IS NOT NULL AND remove_reason IS NOT NULL)",
                       name='ck_demo_record_files_removed'),
    sa.CheckConstraint('size > 0', name='ck_demo_record_files_size'),
    sa.ForeignKeyConstraint(['replaced_by_id'], ['demo_record_files.id']),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_demo_record_files_record', 'demo_record_files', ['record_type', 'record_key'], unique=False)
    op.create_index('uq_demo_record_files_same_file', 'demo_record_files', ['record_type', 'record_key', 'sha256'],
                    unique=True, postgresql_where=sa.text('removed_at IS NULL'))


def downgrade() -> None:
    refuse_if_rows(TABLES)
    op.drop_table('demo_record_files')
