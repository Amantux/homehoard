"""The item history: one writer for the event log, so every path writes it alike.

services/history.log_event is the ONLY writer of item_events (the way services/trash.py
is the only reader and writer of a trash payload): it stringifies the old and new
values, records who did it, and prunes the item's log to its newest 200 events. The
row and its prune are one transaction with the caller's — an event is part of the write
it describes, never a commit of its own — so a path that fails rolls the event back
with its change, and a path that commits carries it.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import delete, func

from ..auth import current_user
from ..models import ItemEvent

# Per item, newest kept: a log that grows without bound is a slow timeline and a disk
# leak. The oldest go first, as the Trash's oldest entries do.
MAX_EVENTS_PER_ITEM = 200


def _text(value) -> str | None:
    """A value as the log holds it. None stays None — the columns are nullable, and
    "nothing before" is not the same as the text "None". Anything else — a number, a
    date, a flag — reads the way it was written. A quantity reads the way the app shows
    one: 5, not the column's stored 5.000."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


def log_event(session, item, kind, field=None, old=None, new=None) -> ItemEvent:
    """Record that ``kind`` happened to ``item``: ``field`` changed from ``old`` to
    ``new`` (a purchase or a checkout has no single field).

    The actor is the signed-in user — the same person the Trash records as the one who
    deleted (the api hands current_user() to trash_item; the request holds them on g).
    Every path that logs is a login_required one, so they are there.

    Nothing is committed here: the row and its prune join the caller's transaction."""
    event = ItemEvent(
        item_id=item.id,
        actor=current_user().name,
        kind=kind,
        field=field,
        old_value=_text(old),
        new_value=_text(new),
    )
    session.add(event)
    session.flush()  # so the prune below counts this event
    _prune(session, item.id)
    return event


def _prune(session, item_id) -> None:
    """Keep the newest MAX_EVENTS_PER_ITEM events of one item: the oldest go, by time
    and then by id, so events written in the same instant drop in a known order."""
    total = session.query(func.count(ItemEvent.id)).filter_by(item_id=item_id).scalar()
    excess = total - MAX_EVENTS_PER_ITEM
    if excess <= 0:
        return
    oldest = [row[0] for row in
              session.query(ItemEvent.id).filter_by(item_id=item_id)
              .order_by(ItemEvent.created_at, ItemEvent.id).limit(excess)]
    session.execute(delete(ItemEvent).where(ItemEvent.id.in_(oldest)))