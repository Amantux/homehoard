"""items.snoozed_until + items.checkout_snoozed_until + maintenance_entries.snoozed_until

Snooze an attention item. Each column is the household-local calendar day an
attention row comes back on (stored as UTC midnight, like every other calendar
date in this schema — see app/services/report_dates.py), or NULL when it is not
snoozed. One column per list, so snoozing one alert never quiets another: on
``items``, ``snoozed_until`` is the low-stock (restock) snooze and
``checkout_snoozed_until`` the checkout one; maintenance jobs snooze one entry
at a time via their own copy.

Nullable with no server_default on purpose: NULL means "not snoozed", which is
exactly today's behaviour, so the upgrade is a pure additive no-op for existing
rows and create_all and migrated databases agree.

Idempotent (skips a column already present) with a real downgrade. Dropping a
column on SQLite REBUILDS the table, and items / maintenance_entries are
FK-referenced while this app enforces foreign keys, so the downgrade suspends
enforcement around the rebuild — the same hazard 0015/0020/0022 guard against.
Identifiers in raw SQL go through the dialect's quoting, never an f-string.

Revision ID: 0024_reports_snooze
Revises: 0023_features_item_expires_on
Create Date: 2026-12-25
"""
import sqlalchemy as sa
from alembic import op

revision = "0024_reports_snooze"
down_revision = "0023_features_item_expires_on"
branch_labels = None
depends_on = None

_COLUMNS = (("items", "snoozed_until"), ("items", "checkout_snoozed_until"),
            ("maintenance_entries", "snoozed_until"))


def _columns(table) -> set:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _quote(name: str) -> str:
    return op.get_bind().dialect.identifier_preparer.quote(name)


def upgrade() -> None:
    for table, column in _COLUMNS:
        if column not in _columns(table):
            op.add_column(table, sa.Column(column, sa.DateTime(), nullable=True))


def _drop_column(table: str, column: str) -> None:
    if column not in _columns(table):
        return
    is_sqlite = op.get_bind().dialect.name == "sqlite"
    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute(f"DROP TABLE IF EXISTS {_quote('_alembic_tmp_' + table)}")
            op.execute("PRAGMA foreign_keys=OFF")
    try:
        with op.batch_alter_table(table) as batch:
            batch.drop_column(column)
    finally:
        if is_sqlite:
            with op.get_context().autocommit_block():
                op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    for table, column in reversed(_COLUMNS):
        _drop_column(table, column)
