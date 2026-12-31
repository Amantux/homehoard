"""shopping_list_items: the manual shopping list — items queued to buy

One new, empty table, so the upgrade changes nothing for existing rows. A queue
row lives as long as its item (ON DELETE CASCADE) and its household (ON DELETE
CASCADE), and outlives the account of the person who queued it (SET NULL). The
UniqueConstraint (group_id, item_id) IS the queue's "once" rule: POST
/items/<id>/shopping-list is idempotent because queueing twice is the same row,
enforced as a constraint rather than a check-then-insert race (cf. stocktakes).

Idempotent (created only if absent: the 0001 metadata baseline already builds
it on a fresh database) with a real downgrade.

Revision ID: 0028_shopping_list
Revises: 0027_password_reset
Create Date: 2026-12-28
"""
import sqlalchemy as sa
from alembic import op

revision = "0028_shopping_list"
down_revision = "0027_password_reset"
branch_labels = None
depends_on = None


def _tables() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "shopping_list_items" not in _tables():
        op.create_table(
            "shopping_list_items",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("group_id", sa.String(length=36),
                      sa.ForeignKey("groups.id", ondelete="CASCADE"), nullable=False),
            sa.Column("item_id", sa.String(length=36),
                      sa.ForeignKey("items.id", ondelete="CASCADE"), nullable=False),
            sa.Column("added_by_id", sa.String(length=36),
                      sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("added_at", sa.DateTime(), nullable=False),
            sa.Column("note", sa.Text(), nullable=True),
            sa.UniqueConstraint("group_id", "item_id", name="uq_shopping_list_group_item"),
        )


def downgrade() -> None:
    if "shopping_list_items" in _tables():
        op.drop_table("shopping_list_items")