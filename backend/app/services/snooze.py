"""Snooze filtering for the read paths: which items stay out of sight until
their resurface date arrives.

An item is snoozed while the calendar date of its ``resurface_date`` — in the
household's local zone (``report_dates.today_local``) — is strictly AFTER
today. On the resurface date itself, and every day after, it matches the
normal queries again. Nothing is stored or scheduled: the boundary is computed
per query, so the local day rolling over is all it takes.

Stored dates are naive (a date-only API input stores naive midnight, the same
convention as ``purchase_date``), so the comparison reduces to calendar days:
an item is snoozed when ``resurface_date`` falls on or after the first instant
of tomorrow. A NULL ``resurface_date`` is never snoozed — hence the explicit
IS NULL arm in :func:`not_snoozed_clause`; a bare ``<`` would drop every
undated row from the default reads.
"""
from datetime import datetime, time, timedelta

from ..extensions import db
from ..models import Item
from .report_dates import today_local


def snooze_boundary(group, now=None) -> datetime:
    """The naive start-of-tomorrow boundary for ``group``'s household local
    day: resurface dates on or after it are snoozed, earlier ones (including
    today's) are not. ``now`` is injectable for tests, like ``today_local``."""
    tomorrow = today_local(group, now=now) + timedelta(days=1)
    return datetime.combine(tomorrow, time.min)


def not_snoozed_clause(boundary: datetime):
    """SQL WHERE clause for what a default read shows: no resurface date, or
    one whose day has arrived. NULL-safe by construction."""
    return db.or_(Item.resurface_date.is_(None), Item.resurface_date < boundary)


def snoozed_clause(boundary: datetime):
    """SQL WHERE clause for the ``?snoozed=true`` view: only items whose
    resurface day is still ahead."""
    return Item.resurface_date >= boundary