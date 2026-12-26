"""trash_entries: deleted items, bins and locations, kept for 30 days

One new, empty table, so the upgrade changes nothing for existing rows. An entry goes
with its household (ON DELETE CASCADE) and outlives the account of the person who
deleted it (SET NULL).

Idempotent (the table and each index are created only if absent: the 0001 metadata
baseline already builds them on a fresh database) with a real downgrade. The downgrade
drops what is in the Trash; the files of those entries then belong to nothing and the
orphan sweep removes them.

Revision ID: 0026_trash
Revises: 0025_stocktake
Create Date: 2026-12-26
"""
import sqlalchemy as sa
from alembic import op

revision = "0026_trash"
down_revision = "0025_stocktake"
branch_labels = None
depends_on = None

_INDEXES = {"ix_trash_entries_group_deleted": ["group_id", "deleted_at"],
            "ix_trash_entries_deleted_at": ["deleted_at"]}


def _tables() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "trash_entries" not in _tables():
        op.create_table(
            "trash_entries",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("target_id", sa.String(length=36), nullable=False),
            sa.Column("payload", sa.Text(), nullable=False),
            sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("deleted_at", sa.DateTime(), nullable=False),
            sa.Column("deleted_by_id", sa.String(length=36),
                      sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("group_id", sa.String(length=36),
                      sa.ForeignKey("groups.id", ondelete="CASCADE"), nullable=False),
        )
    # Checked apart from the table: an upgrade cut short between the two would
    # otherwise never get them.
    have = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("trash_entries")}
    for name, columns in _INDEXES.items():
        if name not in have:
            op.create_index(name, "trash_entries", columns)


def downgrade() -> None:
    if "trash_entries" in _tables():  # its indexes go with it
        op.drop_table("trash_entries")
