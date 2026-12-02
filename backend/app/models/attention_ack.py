"""Attention acks — snooze / acknowledge a household alert for one item.

One row per (group, kind, item): ``kind`` is the alert family
('checkout' | 'restock' | 'warranty' | 'maintenance'), ``item_id`` the referenced
item. A pure ack (``until_date`` NULL) closes the alert; a snooze sets
``until_date`` into the future so the digest stops nagging until then.

The (group_id, kind, item_id) unique constraint makes a re-ack an upsert — an
update of the existing row (fresh acked_at / reason / until_date) — rather than a
second ack stacking up.
"""
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import IDMixin, TimestampMixin
from ..timeutil import utcnow


class AttentionAck(IDMixin, TimestampMixin, db.Model):
    __tablename__ = "attention_acks"
    __table_args__ = (
        UniqueConstraint(
            "group_id", "kind", "item_id", name="uq_attention_acks_group_kind_item",
        ),
    )

    # The alert family this ack addresses.
    kind: Mapped[str] = mapped_column(String(16))  # checkout | restock | warranty | maintenance
    reason: Mapped[str] = mapped_column(Text, nullable=True)
    acked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # Snooze target (a future date); NULL = pure ack (closed / past).
    until_date: Mapped[date] = mapped_column(Date, nullable=True)

    group_id: Mapped[str] = mapped_column(String(36), ForeignKey("groups.id"))
    group = relationship("Group", back_populates="attention_acks")

    item_id: Mapped[str] = mapped_column(String(36), ForeignKey("items.id"))
    item = relationship("Item", back_populates="attention_acks")
