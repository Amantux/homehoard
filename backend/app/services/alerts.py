"""The household alert digest — overdue lends, warranties expiring soon, overdue
maintenance. One definition, consumed by the HA summary sensor and the notifier
dispatch so the two never disagree about what counts as an alert.
"""
from datetime import timedelta

from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import Item, MaintenanceEntry
from . import vault
from .report_dates import is_expiring, today_local
from ..timeutil import as_utc, utcnow

# Warranties within this window are "expiring soon" for alerting purposes.
WARRANTY_SOON_DAYS = 30

# Checkouts due back within this window (inclusive of today and day N) are
# "due soon": nudge the borrower or extend the date before it goes overdue.
CHECKOUT_DUE_SOON_DAYS = 3


def digest_items(group_id, *, include_sold=False, include_archived=False):
    """THE one item-visibility policy every alert section draws from.

    Hidden is UNCONDITIONAL (vault.never_hidden): a notification outlives the
    session and is read on whatever phone it lands on, so whatever the sender's
    lock state, a hidden item is never named or counted by the digest.

    Sold and archived are not privacy — they are per-section decisions about
    what still needs attention. They default to excluded, and each section
    states its stance explicitly at its call site.
    """
    q = (vault.never_hidden(db.session.query(Item))
         .filter(Item.group_id == group_id))
    if not include_sold:
        q = q.filter(Item.sold_date.is_(None))
    if not include_archived:
        q = q.filter(Item.archived.is_(False))
    return q


def active_warranty_items(group_id):
    """Items with a future warranty expiry (excludes lifetime + sold).

    Stance: archived INCLUDED (include_archived=True — an archived item can
    still carry a live warranty), sold excluded via digest_items' default,
    hidden unconditional. Behavior-identical to the pre-digest_items query;
    ha.py imports this for ha.summary's warranty lists.
    """
    return (
        digest_items(group_id, include_archived=True)
        .filter(
            Item.lifetime_warranty.is_(False),
            Item.warranty_expires.isnot(None),
        )
        .all()
    )


def open_maintenance(group_id):
    """Scheduled, not-yet-completed maintenance entries for the items the group
    still keeps: nobody services what they sold or archived.

    Stance: digest_items' defaults — sold and archived excluded, hidden
    unconditional. Behavior-identical rebase; ha.py imports this for
    ha.summary's maintenance lists.
    """
    return (
        db.session.query(MaintenanceEntry)
        .options(joinedload(MaintenanceEntry.item))  # digest reads m.item.name
        .filter(
            MaintenanceEntry.item_id.in_(
                digest_items(group_id).with_entities(Item.id)),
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
    # Both checkout sections, stance declared: hidden excluded UNCONDITIONALLY
    # via digest_items — a notification outlives the session, so a hidden
    # item's NAME must never reach one, even when the sending session happens
    # to be vault-unlocked (see vault.never_hidden); archived excluded — an
    # archived item would nag "Overdue for return" forever; sold kept visible
    # ON PURPOSE — a sold-but-unreturned item is the most urgent overdue case,
    # and the same item due back soon is still worth a nudge.
    overdue_checkouts = [
        i for i in digest_items(group_id, include_sold=True)
        if i.checked_out and i.checkout_due and i.checkout_due.date() < today
    ]
    # Disjoint from overdue_checkouts by construction: overdue is strictly
    # before today, this window starts at today (inclusive) — an item is never
    # in both sections.
    checkout_due_soon = [
        i for i in digest_items(group_id, include_sold=True)
        if i.checked_out and i.checkout_due
        and today <= i.checkout_due.date() <= today + timedelta(days=CHECKOUT_DUE_SOON_DAYS)
    ]
    warranty_soon = [
        i for i in active_warranty_items(group_id)
        if is_expiring(i.warranty_expires.date(), WARRANTY_SOON_DAYS, today)
    ]
    maintenance_overdue = [
        m for m in open_maintenance(group_id) if m.scheduled_date.date() < today
    ]
    # Restock stance: hidden excluded UNCONDITIONALLY — include_hidden=False,
    # NOT the default: the dispatcher runs inside a request, and if that session
    # happened to be vault-unlocked the default visibility would put a hidden
    # consumable's NAME on someone's phone. Sold/archived excluded by
    # restock_state's isLow gate — the household no longer keeps them, so
    # nothing is low. A notification outlives the session; never-hidden, like
    # every section above.
    from .restock import restock_suggestions
    low = restock_suggestions(group_id, include_hidden=False)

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
        "text": "\n".join(lines) if lines else "No HomeHoard alerts.",
    }
