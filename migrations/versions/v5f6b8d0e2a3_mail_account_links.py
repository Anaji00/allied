"""mail to company: which company page a mail belongs to, and the matches a person turned down

Revision ID: v5f6b8d0e2a3
Revises: u4e5a7c9d1f5
Create Date: 2026-12-01

Additive only; every step is skipped when already done (safe to run twice). Nothing existing is changed, filled in or deleted:
  mail_log                    account_id, account_match, matched_by, matched_at, linked_by    (nullable; empty for every existing row)
  mail_account_rejections     one row per (sender, account) a person said "not this company" about, so the matcher never suggests it again
Downgrade drops only these columns and that table.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'v5f6b8d0e2a3'
down_revision: Union[str, Sequence[str], None] = 'u4e5a7c9d1f5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (('account_id', sa.String(length=120)), ('account_match', sa.String(length=8)), ('matched_by', sa.String(length=8)),
            ('matched_at', sa.DateTime(timezone=True)), ('linked_by', sa.String(length=320)))


def _cols(table: str) -> set:
    insp = sa.inspect(op.get_bind())
    return {c['name'] for c in insp.get_columns(table)} if table in insp.get_table_names() else set()


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = insp.get_table_names()
    if 'mail_log' in tables:
        have = _cols('mail_log')
        for name, kind in _COLUMNS:
            if name not in have:
                op.add_column('mail_log', sa.Column(name, kind, nullable=True))
        if 'ix_mail_log_account_id' not in {i['name'] for i in insp.get_indexes('mail_log')}:
            op.create_index('ix_mail_log_account_id', 'mail_log', ['account_id'])
    if 'mail_account_rejections' not in tables:
        op.create_table(
            'mail_account_rejections',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('sender', sa.String(length=320), nullable=False, index=True),
            sa.Column('account_id', sa.String(length=120), nullable=False),
            sa.Column('rejected_by', sa.String(length=320), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint('sender', 'account_id', name='ux_mail_rejection'),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if 'mail_account_rejections' in insp.get_table_names():
        op.drop_table('mail_account_rejections')
    if 'mail_log' in insp.get_table_names():
        if 'ix_mail_log_account_id' in {i['name'] for i in insp.get_indexes('mail_log')}:
            op.drop_index('ix_mail_log_account_id', table_name='mail_log')
        have = _cols('mail_log')
        for name, _kind in reversed(_COLUMNS):
            if name in have:
                with op.batch_alter_table('mail_log') as batch:
                    batch.drop_column(name)
