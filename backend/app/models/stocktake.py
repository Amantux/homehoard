from decimal import Decimal
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, false, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import IDMixin, TimestampMixin
from .item import QUANTITY

_OPEN = "status = 'open'"


class Stocktake(IDMixin, TimestampMixin, db.Model):
    """A physical count of one location (its bins included) or one bin.

    open -> applied; a discarded count is deleted. Exactly one of location_id /
    bin_id is set (services/stocktakes.start). Deleting a counted place takes its
    counts with it, in the database: a count of a place that is gone has no use,
    and it must never stop the place being deleted."""

    __tablename__ = "stocktakes"
    # One OPEN count per place, as a constraint rather than a check-then-insert
    # race (cf. jobs). A place belongs to one household, so this is per household
    # too; NULLs are distinct, so the other kind of place never collides.
    __table_args__ = (
        Index("uq_stocktakes_open_location", "location_id", unique=True,
              sqlite_where=text(_OPEN), postgresql_where=text(_OPEN)),
        Index("uq_stocktakes_open_bin", "bin_id", unique=True,
              sqlite_where=text(_OPEN), postgresql_where=text(_OPEN)),
    )

    status: Mapped[str] = mapped_column(String(16), default="open", server_default="open")
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    group_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("locations.id", ondelete="CASCADE"), nullable=True, index=True)
    location = relationship("Location")
    bin_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("bins.id", ondelete="CASCADE"), nullable=True, index=True)
    bin = relationship("Bin")
    lines = relationship("StocktakeLine", back_populates="stocktake",
                         cascade="all, delete-orphan", passive_deletes=True)


class StocktakeLine(IDMixin, TimestampMixin, db.Model):
    """What was counted for one PLACEMENT (ItemHolding), so an item kept in two
    spots is two rows and applying one never touches the other.

    recorded_quantity is what the app said at the moment of counting: a placement
    that no longer holds it has changed since, and is reported, not overwritten.
    Found = counted equals recorded; missing = counted 0."""

    __tablename__ = "stocktake_lines"
    __table_args__ = (
        Index("uq_stocktake_lines_holding", "stocktake_id", "holding_id", unique=True),
    )

    counted_quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    recorded_quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    # Set on the lines whose quantity the apply really wrote.
    applied: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    stocktake_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stocktakes.id", ondelete="CASCADE"))
    stocktake = relationship("Stocktake", back_populates="lines")
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("items.id", ondelete="CASCADE"), index=True)
    item = relationship("Item")
    # A placement can be removed while its item stays: the line survives to say so.
    holding_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("item_holdings.id", ondelete="SET NULL"),
        nullable=True, index=True)
    holding = relationship("ItemHolding")
