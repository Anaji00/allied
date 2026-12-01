"""retire marks, the old-quote follow-up choice, vendor-job dates and the defect log

Revision ID: u4e5a7c9d1f5
Revises: t3d4f6b8c1e4
Create Date: 2026-11-28

One new table (quality_events) and nullable columns only, each added only when missing (safe to run twice). Nothing existing is changed, filled in or deleted:
  orders, rfqs, jobs      retired_at, retired_by, retired_reason     (a manager retires a test or demo record; empty for every existing row)
  rfqs                    last_follow_up_at, followup_outcome, followup_note, followup_by, followup_at   (the per-quote choice for an old quote)
  vendor_jobs             po_received_on, lead_start_on, eta_on, last_chased_on, next_chase_on           (dates the board holds as free text)
Downgrade drops only these columns and the table.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'u4e5a7c9d1f5'
down_revision: Union[str, Sequence[str], None] = 't3d4f6b8c1e4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RETIRE = (('retired_at', sa.DateTime(timezone=True)), ('retired_by', sa.String(length=256)), ('retired_reason', sa.String(length=256)))
_COLUMNS = {
    'orders': _RETIRE,
    'jobs': _RETIRE,
    'rfqs': _RETIRE + (('last_follow_up_at', sa.DateTime(timezone=True)), ('followup_outcome', sa.String(length=16)), ('followup_note', sa.String(length=500)),
                       ('followup_by', sa.String(length=256)), ('followup_at', sa.DateTime(timezone=True))),
    'vendor_jobs': tuple((n, sa.String(length=10)) for n in ('po_received_on', 'lead_start_on', 'eta_on', 'last_chased_on', 'next_chase_on')),
}


def _cols(table: str) -> set:
    insp = sa.inspect(op.get_bind())
    return {c['name'] for c in insp.get_columns(table)} if table in insp.get_table_names() else set()


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for table, cols in _COLUMNS.items():
        if table not in insp.get_table_names():
            continue
        have = _cols(table)
        for name, kind in cols:
            if name not in have:
                op.add_column(table, sa.Column(name, kind, nullable=True))
    if 'quality_events' not in insp.get_table_names():
        op.create_table(
            'quality_events',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('kind', sa.String(length=12), nullable=False),
            sa.Column('job_id', sa.Integer(), nullable=True, index=True),
            sa.Column('order_ref', sa.String(length=64), nullable=True),
            sa.Column('vendor', sa.String(length=256), nullable=True),
            sa.Column('customer', sa.String(length=256), nullable=True),
            sa.Column('description', sa.String(length=1000), nullable=False),
            sa.Column('amount', sa.Numeric(14, 2), nullable=True),
            sa.Column('status', sa.String(length=10), nullable=False),
            sa.Column('outcome', sa.String(length=500), nullable=True),
            sa.Column('created_by', sa.String(length=320), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('closed_by', sa.String(length=320), nullable=True),
            sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if 'quality_events' in insp.get_table_names():
        op.drop_table('quality_events')
    for table, cols in _COLUMNS.items():
        have = _cols(table)
        for name, _kind in reversed(cols):
            if name in have:
                op.drop_column(table, name)
