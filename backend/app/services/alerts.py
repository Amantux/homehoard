"""The household alert digest — overdue lends, warranties expiring soon, overdue
maintenance. One definition, consumed by the HA summary sensor and the notifier
dispatch so the two never disagree about what counts as an alert.
"""
from datetime import timedelta

from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import AttentionAck, Item, MaintenanceEntry
from . import vault
from .report_dates import is_expiring, today_local
from ..timeutil import as_utc, utcnow

# Warranties within this window are "expiring soon" for alerting purposes.
WARRANTY_SOON_DAYS = 30

# Checkouts due back within this window (inclusive of today and day N) are
# "due soon": nudge the borrower or extend the date before it goes overdue.
CHECKOUT_DUE_SOON_DAYS = 3

# The alert families an ack can address — the per-kind keys of the hidden counts.
ATTENTION_KINDS = ("checkout", "restock", "warranty", "maintenance")


def live_hidden_acks(group_id, *, today=None) -> list:
    """The group's live attention acks — the rows the household set aside — with the
    reason and snooze-until they carry, so surfaces can list them (GET /attention/hidden)
    and read paths can key off them.

    An ack hides the row while it is live: a pure ack (``until_date`` NULL) hides the
    alert until it is cleared by hand, a snooze hides it until its ``until_date``. A
    snooze whose date has passed is no longer live, so the row reappears on its own — the
    read paths never have to expire anything.

    ``today`` is the household's local calendar day (the same one the alert comparisons
    use); it defaults to now in the local zone and is injectable for testing.
    """
    day = today if today is not None else today_local(group_id)
    live = db.session.query(AttentionAck).filter_by(group_id=group_id).all()
    return [
        ack for ack in live
        if ack.until_date is None or ack.until_date > day
    ]


def hidden_ack_pairs(group_id, *, today=None) -> set:
    """The (kind, item_id) attention pairs whose row is currently hidden by a live ack."""
    return {
        (ack.kind, ack.item_id)
        for ack in live_hidden_acks(group_id, today=today)
    }


def hidden_attention_counts(group_id, item_ids, *, today=None) -> dict:
    """Per alert family, how many of the live acks sit on ``item_ids`` — the count behind
    the dashboard's "Show N acknowledged" toggle.

    ``item_ids`` is the caller's own visible set, so a surface never counts a row it could
    not show (GET /attention/hidden applies the same vault rule), and the number and the
    rows it stands for can't drift apart.
    """
    counts = {kind: 0 for kind in ATTENTION_KINDS}
    for ack in live_hidden_acks(group_id, today=today):
        if ack.item_id in item_ids and ack.kind in counts:
            counts[ack.kind] += 1
    return counts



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
    attention, so a caller can skip sending a "nothing to report" message.

    Acked and snoozed rows step aside: an ack hides its alert until it is cleared
    by hand (a pure ack) or its snooze runs out (a dated one), and `hiddenAttention`
    carries the per-kind counts of the rows set aside for the household. """
    now = as_utc(now) or utcnow()
    # Warranty/maintenance/checkout-due dates are calendar dates (stored as UTC midnight), so
    # they compare by .date() against the household's local "today" — the day
    # rolls over at local midnight, not UTC's. Never shift the stored value.
    today = today_local(group_id, now=now)
    # never_hidden, like every other item source here: a notification outlives
    # the session, so a hidden item's NAME must never reach one — even when the
    # sending session happens to be vault-unlocked (see vault.never_hidden).
    items = vault.never_hidden(db.session.query(Item)).filter_by(group_id=group_id).all()
    # Acked / snoozed rows step aside here — the same live-ack rule the HA summary
    # applies — so a nag the household already dealt with stops, and a snooze that
    # has run out puts the row back.
    hidden = hidden_ack_pairs(group_id, today=today)


    overdue_checkouts = [
        i for i in items
        if i.checked_out and i.checkout_due and i.checkout_due.date() < today
        and ("checkout", i.id) not in hidden
    ]
    # Disjoint from overdue_checkouts by construction: overdue is strictly
    # before today, this window starts at today (inclusive) — an item is never
    # in both sections.
    checkout_due_soon = [
        i for i in items
        if i.checked_out and i.checkout_due
        and today <= i.checkout_due.date() <= today + timedelta(days=CHECKOUT_DUE_SOON_DAYS)
        and ("checkout", i.id) not in hidden
    ]
    warranty_soon = [
        i for i in active_warranty_items(group_id)
        if is_expiring(i.warranty_expires.date(), WARRANTY_SOON_DAYS, today)
        and ("warranty", i.id) not in hidden
    ]
    maintenance_overdue = [
        m for m in open_maintenance(group_id)
        if m.scheduled_date.date() < today and ("maintenance", m.item_id) not in hidden
    ]
    # include_hidden=False, NOT the default: the dispatcher runs inside a
    # request, and if that session happened to be vault-unlocked the default
    # visibility would put a hidden consumable's NAME on someone's phone. A
    # notification outlives the session; never-hidden, like everything above.
    from .restock import restock_suggestions
    low = [
        r for r in restock_suggestions(group_id, include_hidden=False)
        if ("restock", r["id"]) not in hidden
    ]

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
            f"Warranty expiring within {WARRANTY_SOON_DAYS} days "
            f"({len(warranty_soon)}): {names}")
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
        "maintenanceOverdue": len(maintenance_overdue),
    }
    return {
        "counts": counts,
        "overdueCheckouts": [{"id": i.id, "name": i.name,
                              "to": i.checked_out_to} for i in overdue_checkouts],
        # Sorted by due date, capped at 10 like the text line (the sibling
        # arrays are uncapped; this cap is intentional — the notification
        # names at most 10 and the array mirrors it).
        "checkoutDueSoon": [
            {"id": i.id, "name": i.name, "to": i.checked_out_to,
             "due": i.checkout_due.date().isoformat()}
            for i in sorted(checkout_due_soon, key=lambda x: x.checkout_due)[:10]],
        "warrantyExpiringSoon": [
            {"id": i.id, "name": i.name,
             "expires": i.warranty_expires.date().isoformat()}
            for i in sorted(warranty_soon, key=lambda x: x.warranty_expires)],
        "maintenanceOverdue": [
            {"id": m.id, "name": m.name, "itemId": m.item_id,
             "scheduled": m.scheduled_date.date().isoformat()}
            for m in sorted(maintenance_overdue, key=lambda x: x.scheduled_date)],
        "isEmpty": not any(counts.values()),
        "hiddenAttention": hidden_attention_counts(
            # The digest's own item set (never_hidden): a notification outlives the
            # session, so it counts no row it could not name.
            group_id, {i.id for i in items}, today=today),
        "text": "\n".join(lines) if lines else "No HomeHoard alerts.",
    }
