"""Household-local calendar dates: the "today" behind expiry checks and reports.

Item dates are calendar dates stored as UTC midnight (the UI's date input saves
``YYYY-MM-DD`` -> ``00:00``, see ``test_timezone.py``), so an "is this expiring
soon?" comparison is a calendar-date-vs-calendar-date check against the
household's *local* today — the day that rolls over at local midnight, never
UTC's. The instant comes from the shared timeutil (``utcnow`` -> ``as_utc`` ->
``to_local``, in the configured zone); the stored value is never shifted.
"""
from datetime import date, datetime, timedelta

from ..timeutil import as_utc, to_local, utcnow


def today_local(group, now=None) -> date:
    """The household's local calendar day — the ``today`` expiring checks and
    reports compare stored dates against. Scoped to ``group``'s household; the
    zone itself is the configured ``TZ``.

    ``now`` is injectable for testing, the same way consumers inject ``now``;
    it defaults to the shared :func:`utcnow`.
    """
    instant = as_utc(now) if now is not None else as_utc(utcnow())
    return to_local(instant).date()


def is_expiring(date, window_days: int, today) -> bool:
    """True when ``date`` is within ``window_days`` of ``today`` —
    ``today <= date <= today + timedelta(days=window_days)`` — both window edges
    inclusive. Accepts a ``date`` or ``datetime`` (stored dates are UTC-midnight
    datetimes; both are compared by calendar day) and returns a plain ``bool``.
    """
    day = date.date() if isinstance(date, datetime) else date
    ref = today.date() if isinstance(today, datetime) else today
    return ref <= day <= ref + timedelta(days=window_days)


def is_past_due(value, today) -> bool:
    """True when the calendar date ``value`` is strictly before ``today`` — the
    one "overdue / expired" rule behind every surface: the notifier digest, the
    HA summary, ``/checkouts``, ``/maintenance``, the inventory report and the
    assistant. The due date itself is not past due; the day after is, from the
    household's local midnight. ``None`` is never past due. Accepts a ``date``
    or a stored UTC-midnight ``datetime`` (compared by calendar day, never
    shifted — comparing it as an instant flagged an item overdue on its own due
    date, and from 20:00 the evening before in a zone behind UTC).
    """
    if value is None:
        return False
    day = value.date() if isinstance(value, datetime) else value
    ref = today.date() if isinstance(today, datetime) else today
    return day < ref


def expiry_state(value, window_days: int, today) -> str | None:
    """The one item-expiry rule (``Item.expires_on``): ``"expired"`` when the
    calendar day is past due (:func:`is_past_due` — the expiry day itself is
    not expired), ``"expiring"`` when it falls within ``window_days`` of
    ``today`` (:func:`is_expiring`, both edges inclusive), else ``None``. The
    digest, the HA summary and the restock rows all phrase expiry from this,
    so a row can never be flagged by one surface and read differently on
    another. ``None`` (no expiry date) is never flagged.
    """
    if value is None:
        return None
    if is_past_due(value, today):
        return "expired"
    if is_expiring(value, window_days, today):
        return "expiring"
    return None


def is_snoozed(until, today) -> bool:
    """True while ``until`` — a snooze column's value: the household-local
    calendar day an attention row comes back on, stored as UTC midnight — is
    still ahead of ``today``. The one predicate the push surfaces (notifier
    digest, HA summary, restock_suggestions' default) use to go quiet on a
    snoozed subject. On the day itself the subject is back; an absent or past
    snooze is no silence. The caller passes the column of ITS list
    (``Item.snoozed_until`` for low stock, ``Item.checkout_snoozed_until`` for a
    checkout, ``MaintenanceEntry.snoozed_until``), so one list's snooze never
    quiets another's alert.
    """
    if until is None:
        return False
    day = until.date() if isinstance(until, datetime) else until
    ref = today.date() if isinstance(today, datetime) else today
    return day > ref
