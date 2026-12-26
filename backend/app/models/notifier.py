from datetime import datetime

from sqlalchemy import String, Boolean, DateTime, Integer, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import IDMixin, TimestampMixin


class Notifier(IDMixin, TimestampMixin, db.Model):
    __tablename__ = "notifiers"

    name: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(2048))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Delivery state of the most recent dispatch (migration 0021). All
    # nullable — NULL means "never sent". POST /notifiers/dispatch
    # read-modify-writes these after every send (one commit per dispatch);
    # nothing else reads or writes them.
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    consecutive_failures: Mapped[int | None] = mapped_column(Integer, nullable=True)

    group_id: Mapped[str] = mapped_column(String(36), ForeignKey("groups.id"))
    group = relationship("Group", back_populates="notifiers")

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    user = relationship("User", back_populates="notifiers")
