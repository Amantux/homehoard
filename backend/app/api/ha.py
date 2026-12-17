"""Consolidated read endpoints for the Home Assistant integration.

Two endpoints keep HA polling cheap and power the richer entities:

* ``/api/v1/ha/summary``  – one call with totals + "needs attention" counts.
* ``/api/v1/ha/calendar`` – warranty-expiry and scheduled-maintenance events,
  consumed by the HomeHoard Calendar entity.
"""
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, request
from sqlalchemy import or_

from ..extensions import db
from ..models import Item, Bin, Label, Location
from ..auth import login_required, current_group
from .lookup import item_where
from ..services import money
# The five attention rules — canonical rows, windows, the overdue flag — are
# declared once in alerts.py and shared with the notifier dispatch, so the
# summary sensor and notifications never disagree about what counts as an
# alert. (calendar() still renders the raw warranty/maintenance queries.)
from ..services.alerts import (
    ATTENTION_RULES,
    active_warranty_items as _active_warranty_items,
    in_window,
    local_today,
    open_maintenance as _open_maintenance,
)
from ..services import vault
from ..timeutil import as_utc, utcnow

bp = Blueprint("ha", __name__)

# The attention rules by key — the same table alert_digest loops over, so
# /ha/summary reads each rule's rows and window instead of re-declaring them.
_RULES = {rule.key: rule for rule in ATTENTION_RULES}

# How many restock suggestions the Overview cards list. The rule's `cap` is
# the digest's text-line cap; this is the summary's own list cap.
_RESTOCK_ITEMS_CAP = 20


def _parse(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    # Any offset (not just a literal "+00:00") → naive UTC, how rows are stored.
    return as_utc(parsed).replace(tzinfo=None)


@bp.get("/ha/summary")
@login_required
def summary():
    gid = current_group().id
    now = utcnow()
    # The household's local calendar day — the same "today" the digest's rules
    # compare against (alerts.local_today), so the two surfaces never disagree
    # about what is expiring, due or overdue.
    today = local_today(now)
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

    # The attention rules, read from the shared table: rows_fn returns the
    # canonical never-hidden rows (the superset every surface projects from),
    # and the rule carries the window and the overdue flag, so these counts
    # equal the digest's by construction.
    checkout_rows = _RULES["overdueCheckouts"].rows_fn(gid, today)
    restock = _RULES["restock"].rows_fn(gid, today)

    warranty = _RULES["warrantyExpiringSoon"]
    warranty_rows = warranty.rows_fn(gid, today)
    exp_30 = [r for r in warranty_rows
              if in_window(today, r["warranty_expires"].date(),
                           warranty.window_days)]
    exp_90 = [r for r in warranty_rows
              if in_window(today, r["warranty_expires"].date(),
                           warranty.extended_window_days)]

    maintenance = _RULES["maintenanceOverdue"]
    maint_rows = maintenance.rows_fn(gid, today)
    overdue = len(maintenance.select_fn(maint_rows, today))
    upcoming_30 = len([r for r in maint_rows
                       if in_window(today, r["scheduled"].date(),
                                    maintenance.extended_window_days)])

    # Overview lists — power the Home Assistant "Overview" dashboard cards.
    # never_hidden, NOT items(): these names land in HA's sensor attributes and the
    # recorder, which outlive any unlock of this credential (MCP shares the
    # integration token).
    named = vault.never_hidden(db.session.query(Item).filter(Item.group_id == gid))
    recent_items = named.order_by(Item.created_at.desc()).limit(6).all()
    locations = (
        db.session.query(Location)
        .filter_by(group_id=gid)
        .order_by(Location.name.asc())
        .all()
    )

    from ..services.restock import in_several_places
    # oneTap: POST /restock/<id>/restocked will take it, so a "Bought it"
    # button is worth offering — except where the item sits in several places
    # and there is no single placement to add to. SQL-side and
    # summary-specific; the rule's rows are the never-hidden feed itself.
    restock_shown = restock[:_RESTOCK_ITEMS_CAP]
    several = in_several_places([r["id"] for r in restock_shown])

    return jsonify(
        {
            "health": True,
            # Low consumables — the to-do/shopping feed for HA (same policy as
            # GET /restock and the notifier digest). Only an unlocked session's
            # /restock also lists hidden items, so the Dashboard's count, which comes
            # from here, can be lower than that page's.
            "restock": {
                "count": len(restock),
                "items": [{"id": r["id"], "name": r["name"],
                           "onHand": r["onHand"],
                           "suggestedQuantity": r["suggestedQuantity"],
                           "oneTap": r["id"] not in several}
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
            "checkedOutItems": [
                {"id": r["id"], "name": r["name"], "to": r["to"],
                 "overdue": r["overdue"],
                 # Whole calendar days past the due date, counted against the
                 # same local today as `overdue` — the digest prints "- Nd
                 # overdue" and ranks by it. 0 when not overdue or never given
                 # a due date, so consumers need no None check.
                 "daysOverdue": (today - r["checkout_due"].date()).days
                 if r["overdue"] else 0}
                for r in checkout_rows
            ],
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
                "checkedOut": len(checkout_rows),
            },
            "warrantiesExpiring": {
                "days30": len(exp_30),
                "days90": len(exp_90),
                # Rows arrive soonest-first in the rule's order; project_fn
                # renders exactly this item shape.
                "items": [warranty.project_fn(r) for r in exp_90],
            },
            "maintenance": {
                "overdue": overdue,
                "upcoming30": upcoming_30,
                "entries": [
                    {
                        "id": r["id"], "name": r["name"], "itemId": r["item_id"],
                        "itemName": r["item_name"],
                        "scheduled": r["scheduled"].date().isoformat(),
                        "overdue": r["overdue"],
                    }
                    for r in maint_rows
                ],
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
