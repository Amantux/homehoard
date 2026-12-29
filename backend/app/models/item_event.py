from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import IDMixin, utcnow


class ItemEvent(IDMixin, db.Model):
    """One thing that happened to an item — its history, kept the way maintenance and
    checkout history are.

    Written only through services/history.log_event, which stringifies the values,
    records who did it, and keeps the newest 200 events per item. The events go with
    the item when it is deleted: the Trash snapshots them first, so a restore brings
    the history back, and once the item is gone for good the ORM takes the log with
    it, as it does checkout and maintenance rows."""

    __tablename__ = "item_events"
    # One item's events in time order. The timeline reads them newest-first and the
    # prune oldest-first; both walk this index.
    __table_args__ = (Index("ix_item_events_item_created", "item_id", "created_at"),)

    item_id: Mapped[str] = mapped_column(String(36), ForeignKey("items.id"))
    item = relationship("Item", back_populates="events")

    # Who did it, as the name read at the time: an account can be deleted and the
    # history stays, as a checkout keeps the person it was out to.
    actor: Mapped[str] = mapped_column(String(255))
    # edit | purchase | restock | checkout | checkin | stocktake | merge
    kind: Mapped[str] = mapped_column(String(16))
    # The field that changed, when one did; a purchase or a checkout has no single field.
    field: Mapped[str | None] = mapped_column(String(255), nullable=True)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)