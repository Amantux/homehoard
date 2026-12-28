"""The household alert digest — overdue lends, warranties and items expiring
soon, overdue maintenance. One definition, consumed by the HA summary sensor
and the notifier dispatch so the two never disagree about what counts as an
alert.
"""
from datetime import datetime, timedelta

from sqlalchemy import and_, or_
from sqlalchemy.orm import joinedload, selectinload

from ..extensions import db
from ..models import Item, MaintenanceEntry
from . import reasons, vault
from .report_dates import (expiry_state, is_expiring, is_past_due, is_snoozed,
                           today_local)
from ..timeutil import as_utc, utcnow

# Warranties within this window are "expiring soon" for alerting purposes.
WARRANTY_SOON_DAYS = 30

# Checkouts due back within this window (inclusive of today and day N) are
# "due soon": nudge the borrower or extend the date before it goes overdue.
CHECKOUT_DUE_SOON_DAYS = 3

# Item expiry dates (expires_on) within this window are "expiring soon" too —
# same concept, same window, so one number keeps both honest.
EXPIRING_SOON_DAYS = 30


def active_warranty_items(group_id):
    """Items with a future warranty expiry (excludes lifetime + sold)."""
    return (
        vault.never_hidden(db.session.query(Item))
        .filter(
            Item.group_id == group_id,
            Item.sold_date.is_(None),
            Item.lifetime_warranty.is_(False),
            Item.warranty_expires.isnot(None),
        )
        .all()
    )


def expiring_clause(today):
    """SQL filter: expired, or expiring within EXPIRING_SOON_DAYS of `today`.

    Already-expired stock stays in: for food or medicine "it went off" is the
    more urgent half, and it leaves once someone acts (uses it up, archives it,
    or clears/changes the date). Not sold, not archived, and something left
    (quantity > 0): an empty carton cannot go off. No min-quantity precondition:
    a perishable is worth flagging whether or not it is a tracked consumable.
    Stored dates are UTC midnight, so "on or before the horizon day" is "before
    the midnight after it" — the SQL form of report_dates.expiry_state() being
    non-None, which every row built from this set then phrases (expiring_row);
    test_expiring_soon pins that the two agree at both edges."""
    after_horizon = datetime.combine(
        today + timedelta(days=EXPIRING_SOON_DAYS + 1), datetime.min.time())
    return and_(
        Item.sold_date.is_(None),
        Item.archived.is_(False),
        or_(Item.quantity.is_(None), Item.quantity > 0),  # NULL: never counted
        Item.expires_on.isnot(None),
        Item.expires_on < after_horizon,
    )


def expiring_items(group_id, today):
    """The expiring set (see expiring_clause), soonest first. The one definition
    behind the digest, the HA summary and the dashboard. never_hidden: a
    notification outlives the session (see vault.never_hidden)."""
    return (
        vault.never_hidden(db.session.query(Item))
        .filter(Item.group_id == group_id, expiring_clause(today))
        .options(selectinload(Item.bin))  # the summary says where each one is
        .order_by(Item.expires_on.asc(), Item.name.asc(), Item.id.asc())
        .all()
    )


def expiring_row(i, today) -> dict:
    """The wire shape of one expiring item (digest + HA summary + the MCP
    items_expiring tool, which reads the summary's rows). ``expired`` is the
    shared calendar-day rule (report_dates.expiry_state), the one the restock
    rows' isExpiringSoon flag and the digest's text line use too.

    The flag and the row's reason come from that one comparison, so a row can
    never say "expired" while its sentence says "expires today": an expired
    row carries item_expired with the whole days since, the rest
    item_expiring_soon with the window (services/reasons.py owns the shapes).

    ``quantity`` is the item's on-hand number, 0 when never counted: the row's
    one-tap "used it up" posts exactly this (a restock row posts its
    suggestedQuantity the same way — the button carries one number). Additive
    like ``reason``: row selection, counts and the digest text are untouched."""
    from ..schemas.serializers import num  # local: schemas imports services
    day = i.expires_on.date()
    expired = expiry_state(day, EXPIRING_SOON_DAYS, today) == "expired"
    if expired:
        reason = reasons.make_reason(reasons.ITEM_EXPIRED, expires=day.isoformat(),
                                     daysExpired=(today - day).days)
    else:
        reason = reasons.make_reason(reasons.ITEM_EXPIRING_SOON,
                                     days=EXPIRING_SOON_DAYS, expires=day.isoformat())
    return {"id": i.id, "name": i.name, "expires": day.isoformat(),
            "expired": expired, "reason": reason,
            # num() keeps a Decimal off the wire as a JSON number, int when
            # integral — the same contract as every other quantity. `or 0`
            # mirrors expiring_clause's "never counted" NULL tolerance: the
            # row posts what the item counts, never a guess.
            "quantity": num(i.quantity or 0)}


def open_maintenance(group_id):
    """Scheduled, not-yet-completed maintenance entries for the items the group
    still keeps: nobody services what they sold or archived."""
    return (
        vault.never_hidden(db.session.query(MaintenanceEntry)
                           .join(Item, Item.id == MaintenanceEntry.item_id))
        .options(joinedload(MaintenanceEntry.item))  # digest reads m.item.name
        .filter(
            Item.group_id == group_id,
            Item.archived.is_(False),
            Item.sold_date.is_(None),
            MaintenanceEntry.completed_date.is_(None),
            MaintenanceEntry.scheduled_date.isnot(None),
        )
        .all()
    )


def alert_digest(group_id, now=None):
    """Structured digest plus a plain-text summary for a notification body.

    `now` is injectable for testing. `isEmpty` is True when nothing needs
    attention, so a caller can skip sending a "nothing to report" message."""
    now = as_utc(now) or utcnow()
    # Warranty/maintenance/checkout-due dates are calendar dates (stored as UTC midnight), so
    # they compare by .date() against the household's local "today" — the day
    # rolls over at local midnight, not UTC's. Never shift the stored value.
    today = today_local(group_id, now=now)
    # never_hidden, like every other item source here: a notification outlives
    # the session, so a hidden item's NAME must never reach one — even when the
    # sending session happens to be vault-unlocked (see vault.never_hidden).
    items = vault.never_hidden(db.session.query(Item)).filter_by(group_id=group_id).all()
    # A snoozed checkout goes quiet on both checkout sections until the day it
    # comes back (report_dates.is_snoozed, on the CHECKOUT column — a low-stock
    # snooze never quiets a late loan); warranties are never snoozed — an
    # expiring warranty is money, not a nag. The app's /checkouts list keeps it.
    lent = [i for i in items if not is_snoozed(i.checkout_snoozed_until, today)]

    overdue_checkouts = [
        i for i in lent
        if i.checked_out and is_past_due(i.checkout_due, today)
    ]
    # Disjoint from overdue_checkouts by construction: overdue is strictly
    # before today, this window starts at today (inclusive) — an item is never
    # in both sections.
    checkout_due_soon = [
        i for i in lent
        if i.checked_out and i.checkout_due
        and today <= i.checkout_due.date() <= today + timedelta(days=CHECKOUT_DUE_SOON_DAYS)
    ]
    warranty_soon = [
        i for i in active_warranty_items(group_id)
        if is_expiring(i.warranty_expires.date(), WARRANTY_SOON_DAYS, today)
    ]
    expiring_rows = [expiring_row(i, today) for i in expiring_items(group_id, today)]
    maintenance_overdue = [
        m for m in open_maintenance(group_id)
        if is_past_due(m.scheduled_date, today) and not is_snoozed(m.snoozed_until, today)
    ]
    # include_hidden=False, NOT the default: the dispatcher runs inside a
    # request, and if that session happened to be vault-unlocked the default
    # visibility would put a hidden consumable's NAME on someone's phone. A
    # notification outlives the session; never-hidden, like everything above.
    # Snoozed consumables drop out too (restock_suggestions' default).
    from .restock import restock_suggestions
    low = restock_suggestions(group_id, include_hidden=False, now=now)

    # Tap-through links make the digest actionable — but only when the operator
    # told us the browser-facing URL (PUBLIC_URL): under ingress the server
    # cannot derive it, and a wrong guess is a broken link on a phone.
    from flask import current_app, has_app_context
    base = ""
    if has_app_context():
        base = (current_app.config.get("PUBLIC_URL") or "").rstrip("/")

    def _link(path):
        return f" {base}/#{path}" if base else ""

    lines = []
    if overdue_checkouts:
        names = ", ".join(
            f"{i.name}" + (f" (to {i.checked_out_to})" if i.checked_out_to else "")
            for i in overdue_checkouts[:10])
        lines.append(f"Overdue for return ({len(overdue_checkouts)}): {names}."
                     + _link("/checkouts"))
    if checkout_due_soon:
        names = ", ".join(
            f"{i.name}" + (f" (to {i.checked_out_to})" if i.checked_out_to else "")
            for i in sorted(checkout_due_soon, key=lambda x: x.checkout_due)[:10])
        lines.append(
            f"Due back within {CHECKOUT_DUE_SOON_DAYS} days ({len(checkout_due_soon)}): {names}."
            + _link("/checkouts"))
    if low:
        names = ", ".join(f"{r['name']} (buy {r['suggestedQuantity']:g})"
                          for r in low[:10])
        lines.append(f"Running low ({len(low)}): {names}." + _link("/restock"))
    if warranty_soon:
        names = ", ".join(
            f"{i.name} — {i.warranty_expires.date().isoformat()}"
            for i in sorted(warranty_soon, key=lambda x: x.warranty_expires)[:10])
        lines.append(
            f"Warranty expires within {WARRANTY_SOON_DAYS} days "
            f"({len(warranty_soon)}): {names}")
    if expiring_rows:
        # Same shape as the warranty line, no tap-through link: the date is the
        # whole message. Expired rows say so — "Milk — 2026-12-01" alone reads
        # like a future date. Phrased from the rows, so text and rows agree.
        names = ", ".join(
            f"{r['name']} — " + ("expired " if r["expired"] else "") + r["expires"]
            for r in expiring_rows[:10])
        lines.append(f"Expired, or expires within {EXPIRING_SOON_DAYS} days "
                     f"({len(expiring_rows)}): {names}")
    if maintenance_overdue:
        names = ", ".join(
            f"{m.name}" + (f" [{m.item.name}]" if m.item else "")
            for m in sorted(maintenance_overdue, key=lambda x: x.scheduled_date)[:10])
        lines.append(f"Maintenance overdue ({len(maintenance_overdue)}): {names}."
                     + _link("/maintenance"))

    counts = {
        "restock": len(low),
        "overdueCheckouts": len(overdue_checkouts),
        "checkoutDueSoon": len(checkout_due_soon),
        "warrantyExpiringSoon": len(warranty_soon),
        "expiringSoon": len(expiring_rows),
        "maintenanceOverdue": len(maintenance_overdue),
    }
    return {
        "counts": counts,
        # Every row explains itself where the row is built, from the very date
        # values the section's filter compared (services/reasons.py owns the
        # shapes; the frontend formats the sentence). `reason` is additive —
        # row selection, counts and text are untouched. Low rows come from
        # restock_suggestions and already carry below_minimum from
        # restock_state(); the digest passes them through, never re-explains.
        "overdueCheckouts": [
            {"id": i.id, "name": i.name, "to": i.checked_out_to,
             "reason": reasons.make_reason(
                 reasons.OVERDUE_CHECKOUT,
                 due=i.checkout_due.date().isoformat())}
            for i in overdue_checkouts],
        # Sorted by due date, capped at 10 like the text line (the sibling
        # arrays are uncapped; this cap is intentional — the notification
        # names at most 10 and the array mirrors it).
        "checkoutDueSoon": [
            {"id": i.id, "name": i.name, "to": i.checked_out_to,
             "due": i.checkout_due.date().isoformat()}
            for i in sorted(checkout_due_soon, key=lambda x: x.checkout_due)[:10]],
        "warrantyExpiringSoon": [
            {"id": i.id, "name": i.name,
             "expires": i.warranty_expires.date().isoformat(),
             # `expires` travels in the params too: the window alone cannot
             # phrase the row ("in N days" vs "today"), the date can.
             "reason": reasons.make_reason(
                 reasons.WARRANTY_EXPIRING_SOON,
                 days=WARRANTY_SOON_DAYS,
                 expires=i.warranty_expires.date().isoformat())}
            for i in sorted(warranty_soon, key=lambda x: x.warranty_expires)],
        "expiringSoon": expiring_rows,
        "maintenanceOverdue": [
            {"id": m.id, "name": m.name, "itemId": m.item_id,
             "itemName": m.item.name if m.item else "",
             "scheduled": m.scheduled_date.date().isoformat(),
             "reason": reasons.make_reason(
                 reasons.MAINTENANCE_OVERDUE,
                 scheduled=m.scheduled_date.date().isoformat())}
            for m in sorted(maintenance_overdue, key=lambda x: x.scheduled_date)],
        "isEmpty": not any(counts.values()),
        "text": "\n".join(lines) if lines else "No HomeHoard alerts.",
    }
