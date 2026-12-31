"""items.expires_on — optional per-item expiry date (consumables, medicines)

Nullable, no server default, no backfill: an item without an expiry keeps
NULL, and every reader treats NULL as "does not expire". Additive column
only, so this applies and reverses cleanly. The DOWNGRADE still needs the
FK dance: dropping a column on SQLite REBUILDS the table, items is
FK-referenced (holdings, attachments, ...) and this app enforces foreign
keys — the exact hazard that wedged sibling migrations before.

Revision ID: 0023_features_item_expires_on
Revises: 0022_session_membership
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0023_features_item_expires_on"
down_revision = "0022_session_membership"
branch_labels = None
depends_on = None


def _columns(table) -> set:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if "expires_on" not in _columns("items"):
        op.add_column("items", sa.Column("expires_on", sa.DateTime(),
                                         nullable=True))


def downgrade() -> None:
    if "expires_on" not in _columns("items"):
        return
    is_sqlite = op.get_bind().dialect.name == "sqlite"
    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute('DROP TABLE IF EXISTS "_alembic_tmp_items"')
            op.execute("PRAGMA foreign_keys=OFF")
    try:
        with op.batch_alter_table("items") as batch:
            batch.drop_column("expires_on")
    finally:
        if is_sqlite:
            with op.get_context().autocommit_block():
                op.execute("PRAGMA foreign_keys=ON")
