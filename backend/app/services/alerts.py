"""The household alert digest — overdue lends, warranties expiring soon, overdue
maintenance. One definition, consumed by the HA summary sensor and the notifier
dispatch so the two never disagree about what counts as an alert.
"""
from datetime import timedelta

from sqlalchemy import and_, or_
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import Item, MaintenanceEntry
from . import report_registry
from . import vault
from .report_dates import is_expiring, today_local
from .report_row import SCHEMA_VERSION
from ..timeutil import as_utc, utcnow

# Warranties within this window are "expiring soon" for alerting purposes.
WARRANTY_SOON_DAYS = 30

# Checkouts due back within this window (inclusive of today and day N) are
# "due soon": nudge the borrower or extend the date before it goes overdue.
CHECKOUT_DUE_SOON_DAYS = 3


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
    still keeps: nobody services what they sold or archived.

    LEFT JOIN on the item, so a maintenance entry whose item row is gone is
    surfaced with the item unset and can be flagged as an orphan instead of being
    silently dropped. Only the join key rides in the ON clause — a WHERE-level
    filter would drop the unmatched rows that make the left join useful; the
    item-side visibility predicates are applied here behind a NULL-safe OR so a
    missing item still comes back as an orphan.
    """
    return (
        vault.never_hidden(
            db.session.query(MaintenanceEntry),
            onclause=Item.id == MaintenanceEntry.item_id,
        )
        .options(joinedload(MaintenanceEntry.item))  # digest reads m.item.name
        .filter(
            MaintenanceEntry.completed_date.is_(None),
            MaintenanceEntry.scheduled_date.isnot(None),
            or_(
                # The item row is gone -> the alert outlives it and is an orphan.
                Item.id.is_(None),
                and_(
                    Item.group_id == group_id,
                    Item.hidden.is_(False),
                    Item.archived.is_(False),
                    Item.sold_date.is_(None),
                ),
            ),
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

    overdue_checkouts = [
        i for i in items
        if i.checked_out and i.checkout_due and i.checkout_due.date() < today
    ]
    # Disjoint from overdue_checkouts by construction: overdue is strictly
    # before today, this window starts at today (inclusive) — an item is never
    # in both sections.
    checkout_due_soon = [
        i for i in items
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
    # include_hidden=False, NOT the default: the dispatcher runs inside a
    # request, and if that session happened to be vault-unlocked the default
    # visibility would put a hidden consumable's NAME on someone's phone. A
    # notification outlives the session; never-hidden, like everything above.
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

    # Orphan rows: an entry can outlive the item it points at. Flag it — read-only,
    # we never create or repair the dangling reference — and surface how many rows
    # are affected. One existence query covers the whole digest's item ids.
    item_ids = {i.id for i in overdue_checkouts}
    item_ids |= {i.id for i in warranty_soon}
    item_ids |= {m.item_id for m in maintenance_overdue}
    item_ids |= {r["id"] for r in low}
    live_ids = set()
    if item_ids:
        live_ids = {row[0] for row in
                    db.session.query(Item.id).filter(Item.id.in_(list(item_ids))).all()}

    # Rows are registry-produced and re-mapped onto this digest's per-entry keys
    # by the registry's serializers — the digest never hand-builds one. Orphan
    # rows (an entry that outlived the item it points at) are flagged, never
    # dropped and never gated away: the digest surfaces the dangling reference.
    overdue_checkouts_out = [
        {**report_registry.serialize_checkout_overdue_row(
            report_registry.validate_report_row(
                report_registry.build_checkout_overdue_row(
                    i, action_url=f"/#/items/{i.id}"),
                group_id=group_id, db=db),
            i),
         "orphan": i.id not in live_ids}
        for i in overdue_checkouts
    ]
    warranty_soon_out = [
        {**report_registry.serialize_warranty_soon_row(
            report_registry.validate_report_row(
                report_registry.build_warranty_soon_row(
                    i, action_url=f"/#/items/{i.id}"),
                group_id=group_id, db=db),
            i),
         "orphan": i.id not in live_ids}
        for i in sorted(warranty_soon, key=lambda x: x.warranty_expires)
    ]
    maintenance_overdue_out = [
        {**report_registry.serialize_maintenance_overdue_row(
            report_registry.validate_report_row(
                report_registry.build_maintenance_overdue_row(
                    m, action_url="/#/maintenance"),
                group_id=group_id, db=db),
            m),
         "orphan": m.item_id not in live_ids}
        for m in sorted(maintenance_overdue, key=lambda x: x.scheduled_date)
    ]
    low_out = [{**r, "orphan": r["id"] not in live_ids} for r in low]

    orphans = sum(
        bool(e.get("orphan"))
        for entries in (overdue_checkouts_out, warranty_soon_out,
                        maintenance_overdue_out, low_out)
        for e in entries
    )
    if orphans:
        lines.append(f"{orphans} rows point at missing items.")

    counts = {
        "restock": len(low),
        "overdueCheckouts": len(overdue_checkouts),
        "checkoutDueSoon": len(checkout_due_soon),
        "warrantyExpiringSoon": len(warranty_soon),
        "maintenanceOverdue": len(maintenance_overdue),
    }
    return {
        # The digest payload is versioned as a whole: the schema_version travels
        # alongside the digest body (counts / rows / isEmpty / text), not inside each
        # row, so a saved digest can be checked against the current contract on load.
        "schema_version": SCHEMA_VERSION,
        "counts": counts,
        "overdueCheckouts": overdue_checkouts_out,
        # Sorted by due date, capped at 10 like the text line (the sibling
        # arrays are uncapped; this cap is intentional — the notification
        # names at most 10 and the array mirrors it).
        "checkoutDueSoon": [
            {"id": i.id, "name": i.name, "to": i.checked_out_to,
             "due": i.checkout_due.date().isoformat()}
            for i in sorted(checkout_due_soon, key=lambda x: x.checkout_due)[:10]],
        "warrantyExpiringSoon": warranty_soon_out,
        "maintenanceOverdue": maintenance_overdue_out,
        "low": low_out,
        "orphans": orphans,
        "isEmpty": not any(counts.values()),
        "text": "\n".join(lines) if lines else "No HomeHoard alerts.",
    }
