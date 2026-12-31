"""Consolidated read endpoints for the Home Assistant integration.

Two endpoints keep HA polling cheap and power the richer entities:

* ``/api/v1/ha/summary``  – one call with totals + "needs attention" counts.
* ``/api/v1/ha/calendar`` – warranty-expiry and scheduled-maintenance events,
  consumed by the HomeHoard Calendar entity.

Flagged rows in the summary carry a structured ``reason`` built where the
flag is computed (services/reasons.py): low-stock rows (passed through from
restock_suggestions(), which explains every low row; queued shopping-list rows
ride the same feed with a null reason — the queue, not the threshold, put them
there), expiring-warranty rows, expired/expiring item rows (alerts.expiring_row),
overdue maintenance entries and overdue checkouts.
Additive — row selection, counts and the existing row shapes are unchanged.
"""
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, request
from sqlalchemy import or_

from ..extensions import db
from ..models import Item, Bin, Label, Location
from ..auth import login_required, current_group
from .lookup import item_where
from ..services import money
from ..services import reasons
# Shared with the notifier dispatch so the summary sensor and notifications
# never disagree about what counts as an alert.
from ..services.alerts import active_warranty_items as _active_warranty_items
from ..services.alerts import expiring_items as _expiring_items
from ..services.alerts import expiring_row as _expiring_row
from ..services.alerts import open_maintenance as _open_maintenance
from ..services import vault
from ..services.report_dates import is_past_due, is_snoozed
from ..schemas.serializers import iso
from ..timeutil import as_utc, to_local, utcnow

bp = Blueprint("ha", __name__)

# The summary sensor's "expiring soon" window: the days90 count and the items
# list. The reasons on those rows carry this same constant, so an explanation
# can never drift from the filter that selects its rows.
_EXPIRING_WINDOW_DAYS = 90


def _parse(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    # Any offset (not just a literal "+00:00") → naive UTC, how rows are stored.
    return as_utc(parsed).replace(tzinfo=None)


def _maintenance_row(m, today):
    """One open-maintenance entry for the summary.

    A full listing, so only the overdue entries explain themselves: the flag
    and its reason are built together from the same date comparison, with
    daysOverdue that comparison's own day count (the shape comes from
    services/reasons.py). An unflagged row carries no reason.

    A snoozed job is not flagged until the day it comes back: ``overdue`` is
    what the sensor, the daily-digest blueprint and the Dashboard nag on, so a
    snooze has to quiet it here, the same rule the notifier digest applies.
    The row stays listed (it is still open), carrying ``snoozedUntil``.
    """
    scheduled = m.scheduled_date.date()
    is_overdue = is_past_due(scheduled, today) and not is_snoozed(m.snoozed_until, today)
    row = {
        "id": m.id, "name": m.name, "itemId": m.item_id,
        "itemName": m.item.name if m.item else None,
        "scheduled": scheduled.isoformat(),
        "overdue": is_overdue,
        "snoozedUntil": iso(m.snoozed_until),
    }
    if is_overdue:
        row["reason"] = reasons.make_reason(
            reasons.MAINTENANCE_OVERDUE,
            scheduled=scheduled.isoformat(),
            daysOverdue=(today - scheduled).days)
    return row


def _checkout_row(i, today):
    """One active checkout for the summary — same pattern as
    _maintenance_row(): the overdue flag and its reason come from the same
    due-date comparison, so a row can never carry a reason its flag didn't
    earn. An unflagged row (including one with no due date) carries none.
    A snoozed checkout is not flagged until the day it comes back, exactly as
    _maintenance_row(); it stays listed (it is still out)."""
    due = i.checkout_due.date() if i.checkout_due else None
    is_overdue = is_past_due(due, today) and not is_snoozed(i.checkout_snoozed_until, today)
    row = {
        "id": i.id, "name": i.name, "to": i.checked_out_to,
        "overdue": is_overdue,
        # The checkout's own snooze (a low-stock snooze never quiets a loan).
        "snoozedUntil": iso(i.checkout_snoozed_until),
        # Whole calendar days past the due date, counted against the same local
        # today as `overdue` — the digest prints "- Nd overdue" and ranks by it.
        # 0 when not overdue or never given a due date, so consumers need no
        # None check.
        "daysOverdue": (today - due).days if is_overdue else 0,
    }
    if is_overdue:
        row["reason"] = reasons.make_reason(
            reasons.OVERDUE_CHECKOUT,
            due=due.isoformat(),
            daysOverdue=(today - due).days)
    return row


@bp.get("/ha/summary")
@login_required
def summary():
    gid = current_group().id
    now = utcnow()
    # Calendar dates (warranty, maintenance) compare by .date() against the
    # household's local day; checkout_due is a calendar date too.
    today = to_local(now).date()
    # Aggregates and short lists in SQL: the summary never loads every item.
    def items():
        return vault.visible(db.session.query(Item).filter(Item.group_id == gid))

    # Value stays a Python sum over (price, qty) columns only: money.total
    # rounds each line to cents, which a SQL SUM(price * qty) would not.
    priced = vault.visible(
        db.session.query(Item.purchase_price, Item.quantity, Item.insured)
        .filter(Item.group_id == gid)
    ).all()
    total_value = money.total((p, q) for p, q, _ in priced)
    insured_value = money.total((p, q) for p, q, ins in priced if ins)
    item_count = len(priced)

    warranty_items = _active_warranty_items(gid)
    exp_30 = [i for i in warranty_items if today <= i.warranty_expires.date() <= today + timedelta(days=30)]
    exp_90 = [i for i in warranty_items if today <= i.warranty_expires.date() <= today + timedelta(days=_EXPIRING_WINDOW_DAYS)]

    # Loaded before the rows that say where an item is: while this list is held, each
    # location and parent comes from the session, not from one more query per row.
    locations = (
        db.session.query(Location)
        .filter_by(group_id=gid)
        .order_by(Location.name.asc())
        .all()
    )

    # Expired or expiring within the digest window — the same helper the
    # notifier digest calls, so the dashboard/HA can never disagree with it.
    expiring = _expiring_items(gid, today)
    expiring_rows = [{**_expiring_row(i, today), "where": item_where(i)} for i in expiring]

    maint = _open_maintenance(gid)
    maint_rows = [_maintenance_row(m, today)
                  for m in sorted(maint, key=lambda x: x.scheduled_date)]
    # Counted from the rows' own flag, so a snoozed job leaves the count and
    # the entries' `overdue` together.
    overdue = [r for r in maint_rows if r["overdue"]]
    upcoming_30 = [m for m in maint if today <= m.scheduled_date.date() <= today + timedelta(days=30)]

    # Overview lists — power the Home Assistant "Overview" dashboard cards.
    # never_hidden, NOT items(): these names land in HA's sensor attributes and the
    # recorder, which outlive any unlock of this credential (MCP shares the
    # integration token).
    named = vault.never_hidden(db.session.query(Item).filter(Item.group_id == gid))
    recent_items = named.order_by(Item.created_at.desc()).limit(6).all()
    checked_out_items = named.filter(Item.checked_out.is_(True)).all()

    from ..services.restock import in_several_places, restock_suggestions
    # include_hidden=False, NOT the default, for the same reason as the lists above;
    # and the digest blueprint puts this feed on a phone.
    restock = restock_suggestions(gid, include_hidden=False)
    restock_shown = restock[:20]
    several = in_several_places([r["id"] for r in restock_shown])

    return jsonify(
        {
            "health": True,
            # Low consumables and the shopping-list queue — the to-do/shopping
            # feed for HA (same policy as GET /restock and the notifier digest).
            # Only an unlocked session's /restock also lists hidden items, so
            # the Dashboard's count, which comes from here, can be lower than
            # that page's.
            "restock": {
                "count": len(restock),
                # oneTap: POST /restock/<id>/restocked will take it, so a
                # "Bought it" button is worth offering.
                "items": [{"id": r["id"], "name": r["name"],
                           "onHand": r["onHand"],
                           "suggestedQuantity": r["suggestedQuantity"],
                           "oneTap": r["id"] not in several,
                           # Every low row here explains itself exactly as its
                           # GET /restock row does: restock_suggestions() gives
                           # every low row a below_minimum, so the pass-through
                           # can never disagree with the filter that selected
                           # it. A queued row explains itself with the queue,
                           # not a rule, so its reason is null.
                           "reason": r.get("reason")}
                          for r in restock_shown],
            },
            "group": current_group().name,
            "recentItems": [
                {
                    "id": i.id, "name": i.name, "where": item_where(i),
                    "checkedOut": i.checked_out,
                }
                for i in recent_items
            ],
            "checkedOutItems": [_checkout_row(i, today) for i in checked_out_items],
            "locations": [
                {
                    "id": loc.id, "name": loc.name,
                    "itemCount": len(vault.readable_items(loc.items)), "binCount": len(loc.bins),
                }
                for loc in locations[:12]
            ],
            "totals": {
                "items": item_count,
                "bins": db.session.query(Bin).filter_by(group_id=gid).count(),
                "locations": db.session.query(Location).filter_by(group_id=gid).count(),
                "labels": db.session.query(Label).filter_by(group_id=gid).count(),
                "value": money.out(total_value),
                "insuredValue": money.out(insured_value),
                "withWarranty": items().filter(or_(
                    Item.lifetime_warranty.is_(True), Item.warranty_expires.isnot(None)
                )).count(),
                "checkedOut": len(checked_out_items),
            },
            "warrantiesExpiring": {
                "days30": len(exp_30),
                "days90": len(exp_90),
                "items": [
                    # Every row here passed the 90-day filter above, so each
                    # carries the rule that selected it; ``expires`` rides in
                    # the params so the formatter can phrase the row from the
                    # row's own date.
                    {"id": i.id, "name": i.name,
                     "expires": i.warranty_expires.date().isoformat(),
                     "reason": reasons.make_reason(
                         reasons.WARRANTY_EXPIRING_SOON,
                         days=_EXPIRING_WINDOW_DAYS,
                         expires=i.warranty_expires.date().isoformat())}
                    for i in sorted(exp_90, key=lambda x: x.warranty_expires)
                ],
            },
            # Expired or expiring within the digest window (same helper as the
            # notifier digest). id + name + date + expired; the names land in
            # HA's sensor attributes, so the helper's never-hidden policy is
            # what keeps them out of the recorder.
            "expiringSoon": {
                "count": len(expiring),
                # Counted from the rows' own flag (report_dates.expiry_state),
                # so the count and the rows can never disagree.
                "expired": sum(1 for r in expiring_rows if r["expired"]),
                "items": expiring_rows[:20],
            },
            "maintenance": {
                "overdue": len(overdue),
                "upcoming30": len(upcoming_30),
                "entries": maint_rows,
            },
        }
    )


@bp.get("/ha/calendar")
@login_required
def calendar():
    gid = current_group().id
    start = _parse(request.args.get("start"))
    end = _parse(request.args.get("end"))

    def in_range(d):
        if start and d < start:
            return False
        if end and d > end:
            return False
        return True

    events = []
    for i in _active_warranty_items(gid):
        if in_range(i.warranty_expires):
            day = i.warranty_expires.date()
            events.append(
                {
                    "uid": f"warranty-{i.id}",
                    "summary": f"Warranty expires: {i.name}",
                    "start": day.isoformat(),
                    "end": (day + timedelta(days=1)).isoformat(),
                    "category": "warranty",
                    "itemId": i.id,
                }
            )
    for m in _open_maintenance(gid):
        if in_range(m.scheduled_date):
            day = m.scheduled_date.date()
            events.append(
                {
                    "uid": f"maintenance-{m.id}",
                    "summary": f"Maintenance: {m.name}"
                    + (f" ({m.item.name})" if m.item else ""),
                    "start": day.isoformat(),
                    "end": (day + timedelta(days=1)).isoformat(),
                    "category": "maintenance",
                    "itemId": m.item_id,
                }
            )
    events.sort(key=lambda e: e["start"])
    return jsonify(events)
