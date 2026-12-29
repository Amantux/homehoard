"""item_events: what happened to an item, the newest 200 kept

One new, empty table, so the upgrade changes nothing for existing rows. An event goes
with its item: the ORM's delete-orphan takes the log along when the item is deleted
(the Trash snapshots the events first, so a restore brings them back), as it does
checkout and maintenance history.

Idempotent (the table and the index are created only if absent: the 0001 metadata
baseline already builds them on a fresh database) with a real downgrade. The downgrade
drops what is in the log; the Trash entries hold their own snapshot of it.

Revision ID: 0028_item_events
Revises: 0027_password_reset
Create Date: 2026-12-27
"""
import sqlalchemy as sa
from alembic import op

revision = "0028_item_events"
down_revision = "0027_password_reset"
branch_labels = None
depends_on = None

_INDEXES = {"ix_item_events_item_created": ["item_id", "created_at"]}


def _tables() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "item_events" not in _tables():
        op.create_table(
            "item_events",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("item_id", sa.String(length=36),
                      sa.ForeignKey("items.id"), nullable=False),
            sa.Column("actor", sa.String(length=255), nullable=False),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("field", sa.String(length=255), nullable=True),
            sa.Column("old_value", sa.Text(), nullable=True),
            sa.Column("new_value", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
    # Checked apart from the table: an upgrade cut short between the two would
    # otherwise never get it.
    have = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("item_events")}
    for name, columns in _INDEXES.items():
        if name not in have:
            op.create_index(name, "item_events", columns)


def downgrade() -> None:
    if "item_events" in _tables():  # its index goes with it
        op.drop_table("item_events")