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
# Shared with the notifier dispatch so the summary sensor and notifications
# never disagree about what counts as an alert.
from ..services.alerts import active_warranty_items as _active_warranty_items
from ..services.alerts import open_maintenance as _open_maintenance
from ..services.alerts import hidden_ack_pairs
from ..services.alerts import hidden_attention_counts
from ..services.alerts import recent_ack_actions
from ..services.alerts import snoozed_attention
from ..services.alerts import snoozed_until_by_pair
from ..services.alerts import snoozed_until_field
from ..services import vault
from ..timeutil import as_utc, to_local, utcnow

bp = Blueprint("ha", __name__)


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
    # Calendar dates (warranty, maintenance) compare by .date() against the
    # household's local day; checkout_due is a calendar date too.
    today = to_local(now).date()
    # Acked / snoozed attention rows step aside here — the same live-ack rule the
    # digest applies — and the summary reports how many were set aside.
    hidden = hidden_ack_pairs(gid, today=today)
    # Every snooze record's resurface date, active or not — the same derivation the
    # digest payload makes, so the dashboard and the notification never disagree
    # about which rows were snoozed and when they come back.
    snoozes = snoozed_until_by_pair(gid)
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
    exp_30 = [i for i in warranty_items
              if today <= i.warranty_expires.date() <= today + timedelta(days=30)
              and ("warranty", i.id) not in hidden]
    exp_90 = [i for i in warranty_items
              if today <= i.warranty_expires.date() <= today + timedelta(days=90)
              and ("warranty", i.id) not in hidden]

    maint = [m for m in _open_maintenance(gid) if ("maintenance", m.item_id) not in hidden]
    overdue = [m for m in maint if m.scheduled_date.date() < today]
    upcoming_30 = [m for m in maint if today <= m.scheduled_date.date() <= today + timedelta(days=30)]

    # Overview lists — power the Home Assistant "Overview" dashboard cards.
    # never_hidden, NOT items(): these names land in HA's sensor attributes and the
    # recorder, which outlive any unlock of this credential (MCP shares the
    # integration token).
    named = vault.never_hidden(db.session.query(Item).filter(Item.group_id == gid))
    recent_items = named.order_by(Item.created_at.desc()).limit(6).all()
    checked_out_items = [
        i for i in named.filter(Item.checked_out.is_(True)).all()
        if ("checkout", i.id) not in hidden
    ]
    locations = (
        db.session.query(Location)
        .filter_by(group_id=gid)
        .order_by(Location.name.asc())
        .all()
    )

    from ..services.restock import in_several_places, restock_suggestions
    # include_hidden=False, NOT the default, for the same reason as the lists above;
    # and the digest blueprint puts this feed on a phone.
    restock = [r for r in restock_suggestions(gid, include_hidden=False)
               if ("restock", r["id"]) not in hidden]
    restock_shown = restock[:20]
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
                # oneTap: POST /restock/<id>/restocked will take it, so a
                # "Bought it" button is worth offering.
                "items": [{"id": r["id"], "name": r["name"],
                           "onHand": r["onHand"],
                           "suggestedQuantity": r["suggestedQuantity"],
                           "oneTap": r["id"] not in several}
                          | snoozed_until_field(snoozes, "restock", r["id"])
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
                {
                    "id": i.id, "name": i.name, "to": i.checked_out_to,
                    "overdue": bool(i.checkout_due and i.checkout_due.date() < today),
                }
                | snoozed_until_field(snoozes, "checkout", i.id)
                for i in checked_out_items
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
                "checkedOut": len(checked_out_items),
            },
            "warrantiesExpiring": {
                "days30": len(exp_30),
                "days90": len(exp_90),
                "items": [
                    {"id": i.id, "name": i.name,
                     "expires": i.warranty_expires.date().isoformat()}
                    | snoozed_until_field(snoozes, "warranty", i.id)
                    for i in sorted(exp_90, key=lambda x: x.warranty_expires)
                ],
            },
            "maintenance": {
                "overdue": len(overdue),
                "upcoming30": len(upcoming_30),
                "entries": [
                    {
                        "id": m.id, "name": m.name, "itemId": m.item_id,
                        "itemName": m.item.name if m.item else None,
                        "scheduled": m.scheduled_date.date().isoformat(),
                        "overdue": m.scheduled_date.date() < today,
                    }
                    | snoozed_until_field(snoozes, "maintenance", m.item_id)
                    for m in sorted(maint, key=lambda x: x.scheduled_date)
                ],
            },
            # How many alerts the household has set aside (acked / snoozed) — the
            # dashboard shows this as "N acknowledged" without the rows nagging.
            "hiddenAttention": hidden_attention_counts(hidden),
            # The rows still on an active snooze, with the date each one comes
            # back — the same section the notifier digest carries, so the
            # dashboard can badge a snoozed row without a second read.
            "snoozedAttention": snoozed_attention(gid, today=today),
            # The household's short acknowledgement / snooze log — the dashboard's
            # "Recently handled" feed, newest first, undone actions already gone. The
            # same source of truth as the notifier digest's recentActions.
            "recentActions": recent_ack_actions(gid),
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
