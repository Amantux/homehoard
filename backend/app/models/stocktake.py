"""Stocktake sessions: a physical count of one location or one bin.

A session freezes its SCOPE (exactly one location or bin — the XOR is settled
by the service before the row exists); the expected set is computed live from
holdings at read time, so a stocktake never goes stale against later moves and
apply only writes counts for items still in scope. The one-open-session-per-
group rule is a partial unique index (the jobs table's precedent), not a
check-then-insert hope."""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import IDMixin
from .item import QUANTITY

_OPEN = "status = 'open'"


class StocktakeSession(IDMixin, db.Model):
    """A count of one location (with everything in its bins) or one bin.

    status: open -> applied | cancelled, both terminal (a new session can
    follow). scope_location_id / scope_bin_id: exactly one is set; the FKs are
    plain (no ondelete) so a session keeps pointing at a scope that still
    exists — deleting a referenced location/bin is refused by the FK, the same
    guard every other referencing table relies on."""
    __tablename__ = "stocktake_session"
    __table_args__ = (
        # At most one OPEN session per group — a hard constraint, not a
        # check-then-insert race (cf. uq_jobs_active_per_group_kind).
        Index("uq_stocktake_open_per_group", "group_id", unique=True,
              sqlite_where=text(_OPEN), postgresql_where=text(_OPEN)),
    )

    status: Mapped[str] = mapped_column(String(16), default="open")
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    scope_location_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("locations.id"), nullable=True)
    scope_bin_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("bins.id"), nullable=True)
    group_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("groups.id"), index=True)

    scope_location = relationship("Location")
    scope_bin = relationship("Bin")
    entries = relationship("StocktakeEntry", back_populates="session",
                           cascade="all, delete-orphan")


class StocktakeEntry(IDMixin, db.Model):
    """One scanned item in a session.

    outcome: found | missing. `found` may carry a counted quantity; `missing`
    never does (a missing item has nothing to count, and apply must never read
    a missing as zero). Re-scanning an item UPDATES its entry — one row per
    session+item, so the unique index backs the upsert."""
    __tablename__ = "stocktake_entry"
    __table_args__ = (
        Index("uq_stocktake_entry_session_item", "session_id", "item_id", unique=True),
    )

    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    # Only meaningful for `found`; NULL never zeroes the item on apply.
    counted_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stocktake_session.id"), index=True)
    session = relationship("StocktakeSession", back_populates="entries")
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("items.id", ondelete="CASCADE"), index=True)
    item = relationship("Item")