from datetime import datetime

from decimal import Decimal

from sqlalchemy import (String, Text, Boolean, Integer, Numeric, DateTime, ForeignKey,
                        Index, false, text)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import MONEY, IDMixin, TimestampMixin
from .label import item_labels

# Exact fractional quantity: 9 integer digits, 3 decimals (see migration 0019;
# the API refuses more precision rather than letting the column round it).
QUANTITY = Numeric(12, 3)


class Item(IDMixin, TimestampMixin, db.Model):
    __tablename__ = "items"
    # The per-group asset id must be unique — a bare max()+1 allocation races. Partial
    # so the many imported items left at the 0 sentinel (unassigned) aren't collapsed.
    __table_args__ = (
        Index("uq_items_group_asset", "group_id", "asset_id", unique=True,
              sqlite_where=text("asset_id > 0"), postgresql_where=text("asset_id > 0")),
    )

    name: Mapped[str] = mapped_column(String(255), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    # AI-generated (Ollama web search) searchable description; included in search.
    search_text: Mapped[str] = mapped_column(Text, default="")
    # quantity is fractional (bulk amounts, homebox parity) but EXACT: Numeric
    # so 0.1 + 0.2 holdings sum to 0.3, not 0.30000000000000004 (migration 0019).
    quantity: Mapped[Decimal] = mapped_column(QUANTITY, default=1)
    insured: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    # Vault: hidden items are invisible on EVERY read surface until the caller's
    # session is unlocked with the household passphrase (services/vault.py).
    # Distinct from `archived`, which means "disposed / long-term storage" and is
    # merely filtered out of the default list.
    hidden: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False, index=True)
    # Consumables policy (both optional): an item with a min_quantity is a
    # tracked consumable — at/below it, the restock list suggests topping up to
    # target_quantity (or one past the threshold, when no target is set above it,
    # so that buying the suggestion clears the item). Same exact Numeric as
    # `quantity` (fractional/bulk amounts).
    min_quantity: Mapped[Decimal] = mapped_column(QUANTITY, nullable=True)
    target_quantity: Mapped[Decimal] = mapped_column(QUANTITY, nullable=True)
    # When set, moving this item's container moves its children with it.
    sync_child_locations: Mapped[bool] = mapped_column(Boolean, default=False)

    # asset id is an incrementing per-group human friendly id (e.g. 000-001)
    asset_id: Mapped[int] = mapped_column(Integer, default=0)
    import_ref: Mapped[str] = mapped_column(String(100), default="")

    # Identification
    serial_number: Mapped[str] = mapped_column(String(255), default="")
    model_number: Mapped[str] = mapped_column(String(255), default="")
    manufacturer: Mapped[str] = mapped_column(String(255), default="")
    # Product barcode (UPC/EAN) — links a scan to this item; included in search.
    barcode: Mapped[str] = mapped_column(String(64), default="", index=True)

    # Purchase
    # Money is Decimal in the DB, float on the wire (services.money).
    purchase_price: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    purchase_from: Mapped[str] = mapped_column(String(255), default="")
    purchase_date: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    # Sold
    sold_price: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    sold_to: Mapped[str] = mapped_column(String(255), default="")
    sold_date: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    sold_notes: Mapped[str] = mapped_column(Text, default="")

    # Warranty
    lifetime_warranty: Mapped[bool] = mapped_column(Boolean, default=False)
    warranty_expires: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    warranty_details: Mapped[str] = mapped_column(Text, default="")

    # Optional per-item expiry (consumables, medicines, ...). NULL means "does
    # not expire". A calendar date: stored as UTC midnight, compared by .date()
    # against the household-local "today" — never shifted (the discipline
    # documented in services/alerts.py).
    expires_on: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    # Checked in/out — "yes it's here" (False) vs "no, it's out" (True).
    checked_out: Mapped[bool] = mapped_column(Boolean, default=False)
    checked_out_to: Mapped[str] = mapped_column(String(255), default="")
    checked_out_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    checkout_due: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    # Snooze: the household-local calendar day an attention row comes back on,
    # stored as UTC midnight like every calendar date; NULL = not snoozed
    # (migration 0023). One column per list, so snoozing one alert never quiets
    # the other: snoozed_until is the LOW-STOCK (restock) snooze,
    # checkout_snoozed_until the checkout one (overdue and due soon).
    # Maintenance jobs carry their own copy on MaintenanceEntry.
    snoozed_until: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    checkout_snoozed_until: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    # Relations
    group_id: Mapped[str] = mapped_column(String(36), ForeignKey("groups.id"))
    group = relationship("Group", back_populates="items")

    location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("locations.id"), nullable=True
    )
    location = relationship("Location", back_populates="items")

    # An item may live directly in a location or inside a bin (which is in a
    # location). Bins are containers holding a collection of items.
    bin_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("bins.id"), nullable=True
    )
    bin = relationship("Bin", back_populates="items")

    parent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("items.id"), nullable=True
    )
    parent = relationship("Item", remote_side="Item.id", back_populates="children")
    children = relationship("Item", back_populates="parent")

    labels = relationship("Label", secondary=item_labels, back_populates="items")
    fields = relationship(
        "ItemField", back_populates="item", cascade="all, delete-orphan"
    )
    # Per-placement quantities. `quantity` above is the SUM of these; `location`/
    # `bin` above mirror the primary (largest) holding — both kept in sync so
    # existing single-placement reads keep working. See services/holdings.py.
    holdings = relationship(
        "ItemHolding", back_populates="item", cascade="all, delete-orphan"
    )
    attachments = relationship(
        "Attachment", back_populates="item", cascade="all, delete-orphan"
    )
    maintenance_entries = relationship(
        "MaintenanceEntry", back_populates="item", cascade="all, delete-orphan"
    )
    checkout_entries = relationship(
        "CheckoutEntry", back_populates="item", cascade="all, delete-orphan"
    )
    # The shopping-list queue entry for this item, if it has one: the queue row
    # IS the queue state (unique per group+item, so at most one). item_out
    # reports it as `queued`, and the items list eager-loads it (api/items.py)
    # so the flag costs one query per page, not one per row. Lazy elsewhere:
    # only the surfaces that show the flag ever load it.
    # passive_deletes: the row dies with its item through the FK's ON DELETE
    # CASCADE (trash snapshots it first and puts it back on restore; a merge
    # takes it with the source, as ShoppingListItem documents). Without it the
    # ORM would NULL item_id on item deletion instead — a NOT NULL column, so
    # every delete of a queued item would fail.
    shopping_list_entry = relationship("ShoppingListItem", uselist=False,
                                       back_populates="item", passive_deletes=True)


class ItemField(IDMixin, TimestampMixin, db.Model):
    __tablename__ = "item_fields"

    name: Mapped[str] = mapped_column(String(255))
    # one of: text | number | boolean | time  (matches homebox EntityField)
    type: Mapped[str] = mapped_column(String(50), default="text")
    text_value: Mapped[str] = mapped_column(Text, default="")
    number_value: Mapped[int] = mapped_column(Integer, default=0)
    boolean_value: Mapped[bool] = mapped_column(Boolean, default=False)
    time_value: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    item_id: Mapped[str] = mapped_column(String(36), ForeignKey("items.id"))
    item = relationship("Item", back_populates="fields")


class ItemHolding(IDMixin, TimestampMixin, db.Model):
    """One placement of an item: a quantity in a specific bin/location. An item's
    total quantity is the sum of its holdings; item.location/bin mirror the
    primary (largest) holding for backward compatibility."""

    __tablename__ = "item_holdings"

    quantity: Mapped[Decimal] = mapped_column(QUANTITY, default=1)
    notes: Mapped[str] = mapped_column(String(255), default="")

    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("items.id"), index=True
    )
    item = relationship("Item", back_populates="holdings")

    location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("locations.id"), nullable=True
    )
    location = relationship("Location", back_populates="holdings")
    bin_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("bins.id"), nullable=True
    )
    bin = relationship("Bin", back_populates="holdings")

    group_id: Mapped[str] = mapped_column(String(36), ForeignKey("groups.id"))
