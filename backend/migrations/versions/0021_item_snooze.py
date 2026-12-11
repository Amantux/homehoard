"""items.snoozed_until + maintenance_entries.snoozed_until — per-item snooze

One nullable column per table: the UTC instant until which the subject's
attention is snoozed (the daily digest and HA summary will skip it), or NULL
when it is not snoozed. On `items` the single column covers BOTH restock-low
and checkout-overdue attention; maintenance tasks snooze independently via
their own copy.

Additive columns only, no backfill: NULL means "not snoozed", which is
exactly today's behaviour, so the upgrade is a pure no-op for existing data
and pre-migration code keeps working against the new schema (expand phase —
the read-side rules deploy after this migration). Plain ADD COLUMN, safe on
both SQLite and Postgres, so no batch mode is needed to apply.

The DOWNGRADE is the only destructive step (it drops the columns and any
snooze values with them) and still needs the FK dance: dropping a column on
SQLite REBUILDS the table, and items / maintenance_entries are FK-referenced
while this app enforces foreign keys — same hazard 0015/0016/0018/0020 guard
against.

Revision ID: 0021_item_snooze
Revises: 0020_auth_lifecycle
Create Date: 2026-12-11
"""
import sqlalchemy as sa
from alembic import op

revision = "0021_item_snooze"
down_revision = "0020_auth_lifecycle"
branch_labels = None
depends_on = None

_COLUMNS = (("items", "snoozed_until"), ("maintenance_entries", "snoozed_until"))


def _columns(table) -> set:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    for table, column in _COLUMNS:
        if column not in _columns(table):
            op.add_column(table, sa.Column(column, sa.DateTime(), nullable=True))


def downgrade() -> None:
    for table, column in reversed(_COLUMNS):
        if column not in _columns(table):
            continue
        is_sqlite = op.get_bind().dialect.name == "sqlite"
        if is_sqlite:
            with op.get_context().autocommit_block():
                op.execute(f'DROP TABLE IF EXISTS "_alembic_tmp_{table}"')
                op.execute("PRAGMA foreign_keys=OFF")
        try:
            with op.batch_alter_table(table) as batch:
                batch.drop_column(column)
        finally:
            if is_sqlite:
                with op.get_context().autocommit_block():
                    op.execute("PRAGMA foreign_keys=ON")