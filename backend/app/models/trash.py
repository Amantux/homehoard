from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import IDMixin, utcnow


class TrashEntry(IDMixin, db.Model):
    """One deleted item, bin or location, as a snapshot that can be put back.

    A snapshot and not a deleted_at flag on the row: a flag needs a filter in every query
    that exists, and one that misses it shows deleted data. Here the row is really gone.
    services/trash.py is the only reader and writer of ``payload``."""

    __tablename__ = "trash_entries"
    __table_args__ = (Index("ix_trash_entries_group_deleted", "group_id", "deleted_at"),)

    kind: Mapped[str] = mapped_column(String(16))        # item | bin | location
    name: Mapped[str] = mapped_column(String(255), default="")
    # The id the row had, and gets again.
    target_id: Mapped[str] = mapped_column(String(36))
    payload: Mapped[str] = mapped_column(Text)           # JSON
    # The item was in the vault, so the entry is too (services/vault.visible_trash).
    hidden: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False)
    deleted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    # Outlives the account of the person who deleted it.
    deleted_by_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    deleted_by = relationship("User")
    group_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("groups.id", ondelete="CASCADE"))
    group = relationship("Group", back_populates="trash_entries")
