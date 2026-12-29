"""ShoppingListItem — the household's manual shopping list.

The restock feed lists what the house's POLICIES say is low. This is what the
household itself says it will buy, whatever the policy: an item with no
min_quantity can be queued here, and a queued item shows on the restock list
after the low rows until it is bought. Queueing is idempotent because the row
IS the state: (group_id, item_id) is unique, so queueing twice is the same
entry, not a duplicate — a rule the database enforces, not a check-then-insert
race (cf. Stocktake, whose uniqueness is enforced the same way).

A row is born when the household queues the item and dies with its item: the
item_id FK is ON DELETE CASCADE, so trashing or merging an item takes its
queue entry with it — no orphan rows for items that no longer exist. The
household outlives both: deleting a user keeps the row (SET NULL on
added_by) — "someone queued this to buy" is the household's business, not the
account's.
"""

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import IDMixin, utcnow


class ShoppingListItem(IDMixin, db.Model):
    __tablename__ = "shopping_list_items"
    __table_args__ = (
        UniqueConstraint("group_id", "item_id", name="uq_shopping_list_group_item"),
    )

    # The household and the item queued on the list. CASCADE on both: the row
    # exists only while both its household and its item exist.
    group_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("items.id", ondelete="CASCADE"), nullable=False
    )

    # Who queued it — kept when the account is deleted (the queue survives the
    # person). Nullable: nothing here requires a known human.
    added_by_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    added_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    note = db.Column(Text, nullable=True)  # e.g. "the 40-pack", "ask Ana first"

    group = relationship("Group")
    # passive_deletes, as on Item.shopping_list_entry: the queue row's life is
    # the FK's ON DELETE CASCADE, never an ORM nulling of item_id.
    item = relationship("Item", back_populates="shopping_list_entry",
                        passive_deletes=True)
    added_by = relationship("User")