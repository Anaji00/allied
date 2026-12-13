"""Sage export batch history: one row per file handed out, with the orders in it and whether it was imported or put back

Revision ID: w6a7c9e1f3b4
Revises: v5f6b8d0e2a3
Create Date: 2026-12-04

Additive only; skipped when the table already exists (safe to run twice). Nothing existing is changed, filled in or deleted:
  sage_export_batches   kind, created_by/at, file name and SHA-256, the order numbers in the file, status (downloaded|imported|put_back), who imported / put it back and why
Downgrade drops only that table.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'w6a7c9e1f3b4'
down_revision: Union[str, Sequence[str], None] = 'v5f6b8d0e2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if 'sage_export_batches' in insp.get_table_names():
        return
    op.create_table(
        'sage_export_batches',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('created_by', sa.String(length=320), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('file_name', sa.String(length=120), nullable=False),
        sa.Column('file_sha256', sa.String(length=64), nullable=False),
        sa.Column('order_ids', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False, server_default='downloaded'),
        sa.Column('imported_by', sa.String(length=320), nullable=True),
        sa.Column('imported_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('put_back_by', sa.String(length=320), nullable=True),
        sa.Column('put_back_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('put_back_reason', sa.String(length=500), nullable=True),
    )
    op.create_index('ix_sage_export_batches_kind', 'sage_export_batches', ['kind'])
    op.create_index('ix_sage_export_batches_created_at', 'sage_export_batches', ['created_at'])


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if 'sage_export_batches' in insp.get_table_names():
        op.drop_table('sage_export_batches')
