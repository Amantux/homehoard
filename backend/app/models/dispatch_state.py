"""Per-group digest dispatch state (idea 215: skip-digest-unchanged).

One row per group — ``group_id`` is the natural primary key, so there is no
surrogate id and no TimestampMixin: ``last_sent_at`` / ``last_nudge_at`` ARE
the timestamps (naive UTC, see app/timeutil.py). ``fingerprint`` is the sha256
hex digest of the delivered digest content, computed by the caller — this
model only stores it (hash-only at rest). Ownership edge: deleting a Group
cascades this row away (ORM-enforced; SQLite runs with foreign_keys=ON).

Nothing reads or writes this table yet — the digest dispatch path lands in a
follow-up change.
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..extensions import db
from .base import utcnow


class DispatchState(db.Model):
    __tablename__ = "dispatch_state"

    group_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("groups.id"), primary_key=True, nullable=False)
    # sha256 hex of the last delivered digest's content.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    last_sent_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow)
    last_nudge_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    group = relationship("Group", back_populates="dispatch_state")