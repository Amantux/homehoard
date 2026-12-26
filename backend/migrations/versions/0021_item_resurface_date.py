"""add items.resurface_date — snooze an item until a chosen date

An item may be snoozed: while the calendar date of resurface_date, in the
household's local zone, is in the FUTURE the item stays out of the default
views; on that date itself it is visible again (the filtering is query-time —
there is no background job). Nullable: NULL means "not snoozed", which is
exactly today's behaviour, so this is a pure additive no-op on upgrade.

Plain ``DateTime`` (naive — a date-only API input stores naive midnight, the
purchase_date convention), matching every other date column. No index: the
table is household-scale and the existing date columns are unindexed too.

The metadata-driven baseline (0001) create_all already builds this column on
fresh and newly-adopted databases, so this delta only adds it to databases
stamped before the column existed. Idempotent (skips if present).

The DOWNGRADE drops the column for real. On SQLite a column drop REBUILDS the
table, and items is FK-referenced by half the schema while this app enforces
foreign keys — the same dance 0019/0020 guard against.

Revision ID: 0021_item_resurface_date
Revises: 0020_auth_lifecycle
Create Date: 2026-12-25
"""
import sqlalchemy as sa
from alembic import op

revision = "0021_item_resurface_date"
down_revision = "0020_auth_lifecycle"
branch_labels = None
depends_on = None


def _has_column(table, column) -> bool:
    insp = sa.inspect(op.get_bind())
    return table in insp.get_table_names() and column in {
        c["name"] for c in insp.get_columns(table)
    }


def upgrade() -> None:
    if not _has_column("items", "resurface_date"):
        op.add_column("items", sa.Column("resurface_date", sa.DateTime(),
                                         nullable=True))


def downgrade() -> None:
    if not _has_column("items", "resurface_date"):
        return
    is_sqlite = op.get_bind().dialect.name == "sqlite"
    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute('DROP TABLE IF EXISTS "_alembic_tmp_items"')
            op.execute("PRAGMA foreign_keys=OFF")
    try:
        with op.batch_alter_table("items") as batch:
            batch.drop_column("resurface_date")
    finally:
        if is_sqlite:
            with op.get_context().autocommit_block():
                op.execute("PRAGMA foreign_keys=ON")