"""The report registry: one declarative spec per report the app exposes.

A :class:`ReportSpec` carries a report's whole backend footprint:

- ``id`` — the stable machine id used in URLs (``/api/v1/reports/<id>``).
- ``title`` — the human-facing name (listings, future UIs).
- ``build`` — ``build(db, group_id) -> payload``: turn one group's data into the
  report payload (summary + breakdowns + rows). Valuation, warranty and group
  scoping rules live here, once, per report.
- ``csv_columns`` — optional ordered CSV export headers for the spreadsheet
  export; ``None`` while a report has no export yet.

``REPORTS`` is the ordered registry list. Adding a report means appending a spec;
the blueprint's routes stay thin and delegate to the registered builder.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Group, Item
from ..schemas.serializers import iso, num
from ..services import money
from ..services import reasons
from ..services import vault
from ..services.alerts import alert_digest
from ..services.completeness import COMPLETENESS_FIELDS, completeness_flags
from ..services.report_dates import is_expiring, is_past_due, today_local
from ..timeutil import as_utc, utcnow

_EXPIRING_SOON_DAYS = 60
# Sentinel sorting after any real (aware-UTC) due date.
_FAR_FUTURE = datetime.max.replace(tzinfo=timezone.utc)

# Calendar windows for the inventory report's "expiring" section, in days from
# the household's local today: thisWeek is today..today+7, thisMonth the rest of
# the 30-day window, anything later is not due soon enough to list.
_EXPIRING_WEEK_DAYS = 7
_EXPIRING_MONTH_DAYS = 30

# Attention tiers, most urgent first.
_SEVERITY_ORDER = {"expired": 0, "expiring": 1, "stale": 2, "incomplete": 3}


@dataclass
class ReportSpec:
    """One report: id, title, payload builder, optional CSV export columns."""

    id: str
    title: str
    build: Callable[..., dict]
    csv_columns: Optional[tuple] = None


def _value(i) -> float:
    return money.out(money.line_total(i.purchase_price, i.quantity))


def _warranty_status(i, group, now) -> str:
    """One of: lifetime, active, expiring, expired, none."""
    if i.lifetime_warranty:
        return "lifetime"
    if not i.warranty_expires:
        return "none"
    # Warranty dates are calendar days (stored as UTC midnight), so both
    # "expired" and the "expiring soon" window compare the stored day against
    # the household's local today — the day that rolls over at local midnight,
    # never UTC's. Same rule the alert digest uses; the stored value is never
    # shifted. A warranty ending today is still expiring, expired tomorrow.
    today = today_local(group, now=now)
    if is_past_due(i.warranty_expires, today):
        return "expired"
    if is_expiring(i.warranty_expires.date(), _EXPIRING_SOON_DAYS, today):
        return "expiring"
    return "active"


def _warranty_reason(i, status):
    """The structured reason for a warranty-flagged row, or None.

    Built from the status ``_warranty_status`` just set and the same stored
    calendar day it compared: expiring rows carry the window and the expiry
    date, expired rows the expiry date. The other statuses carry no reason —
    this report lists every item, so there is no selection rule to report.
    """
    if status == "expired":
        return reasons.make_reason(
            reasons.WARRANTY_EXPIRED, expires=i.warranty_expires.date().isoformat())
    if status == "expiring":
        return reasons.make_reason(
            reasons.WARRANTY_EXPIRING_SOON, days=_EXPIRING_SOON_DAYS,
            expires=i.warranty_expires.date().isoformat())
    return None


def _items(gid):
    # Eager-load what _row() touches (location, labels, attachments) so the whole-
    # inventory report is a handful of queries, not N+1 across every item.
    return (vault.visible(db.session.query(Item))
            .filter_by(group_id=gid, archived=False)
            .options(selectinload(Item.location),
                     selectinload(Item.labels),
                     selectinload(Item.attachments))
            .all())


def _row(i, group, now):
    status = _warranty_status(i, group, now)
    r = {
        "id": i.id,
        "name": i.name,
        "location": i.location.name if i.location else "",
        "labels": [lbl.name for lbl in i.labels],
        "serialNumber": i.serial_number or "",
        "purchaseFrom": i.purchase_from or "",
        "purchaseDate": iso(i.purchase_date),
        "purchasePrice": money.out(i.purchase_price) or 0,
        "quantity": num(i.quantity) or 1,
        "lineValue": _value(i),
        "insured": bool(i.insured),
        "warrantyStatus": status,
        "imageId": next((a.document_id for a in i.attachments if a.primary), None),
    }
    reason = _warranty_reason(i, status)
    if reason is not None:
        # Optional, present only on warranty-flagged rows; built from the very
        # status and stored day that set the flag.
        r["reason"] = reason
    # Data-completeness: which key facts this item actually has. Derived from the
    # item itself so the flags and the row can never disagree, and so _row stays
    # the single owner of the per-item shape.
    r["completeness"] = completeness_flags(i)
    return r


def _by(attr_name, items):
    agg = {}
    for i in items:
        objs = i.labels if attr_name == "labels" else (
            [i.location] if i.location else [])
        for o in objs:
            if o is None:
                continue
            b = agg.setdefault(o.id, {"name": o.name, "count": 0, "value": 0.0})
            b["count"] += 1
            b["value"] = round(b["value"] + _value(i), 2)
    return sorted(agg.values(), key=lambda b: b["value"], reverse=True)


def _attention(i, group, now):
    """Every reason this item warrants attention, deduplicated, worst first.

    One item can carry more than one reason at once (a lapsed warranty *and* missing
    purchase facts); they come back merged, so the caller emits a single row.
    """
    reasons = []
    status = _warranty_status(i, group, now)
    if status == "expired":
        exp = as_utc(i.warranty_expires)
        reasons.append({"reason": "warranty_expired", "severity": "expired",
                        "due": exp, "gap": f"warranty expired on {exp.date().isoformat()}"})
    elif status == "expiring":
        exp = as_utc(i.warranty_expires)
        reasons.append({"reason": "warranty_expiring", "severity": "expiring",
                        "due": exp, "gap": f"warranty expires on {exp.date().isoformat()}"})

    if i.checked_out and is_past_due(i.checkout_due, today_local(group, now=now)):
        due = as_utc(i.checkout_due)
        reasons.append({"reason": "checkout_overdue", "severity": "stale", "due": due,
                        "gap": f"still out (to {i.checked_out_to or 'unknown person'})"
                               f" past due {due.date().isoformat()}"})

    missing = []
    if not i.purchase_price:
        missing.append("no purchase price")
    if not i.purchase_date:
        missing.append("no purchase date")
    if not i.lifetime_warranty and not i.warranty_expires:
        missing.append("no warranty")
    if missing:
        reasons.append({"reason": "incomplete_key_facts", "severity": "incomplete",
                        "due": None, "gap": "missing " + ", ".join(missing)})

    seen, out = set(), []
    for r in reasons:
        if r["reason"] in seen:
            continue
        seen.add(r["reason"])
        out.append(r)
    return out


def _attention_rows(items, group, now):
    """One row per item needing attention, severity-ordered then due-date-ordered."""
    rows = []
    for i in items:
        reasons = _attention(i, group, now)
        if not reasons:
            continue
        top = reasons[0]
        rows.append({
            "id": i.id,
            "name": i.name,
            "severity": top["severity"],
            "reasons": [r["reason"] for r in reasons],
            "gap": top["gap"],
            "due": top["due"],
        })

    def _key(r):
        return (_SEVERITY_ORDER.get(r["severity"], len(_SEVERITY_ORDER)),
                r["due"] is None, r["due"] or _FAR_FUTURE)

    rows.sort(key=_key)
    return rows


def _due_bucket(due, today):
    """Calendar bucket for a due date against the household's local today.

    `due` is a stored datetime (a calendar date at UTC midnight); compare its
    `.date()`, never the stored value shifted through a zone — the same
    convention alerts.py uses. expired is strictly before today, thisWeek runs
    through today+7, thisMonth through today+30; anything later is not due soon
    enough to report (None).
    """
    day = due.date()
    if day < today:
        return "expired"
    if day <= today + timedelta(days=_EXPIRING_WEEK_DAYS):
        return "thisWeek"
    if day <= today + timedelta(days=_EXPIRING_MONTH_DAYS):
        return "thisMonth"
    return None


def _expiring_section(items, today):
    """The needs-attention list: warranties about to lapse and checkouts about
    to fall due, bucketed by urgency. Built from the items already loaded for
    the rows, so group scoping, archived exclusion and vault visibility carry
    over untouched. Lifetime warranties and items not actually checked out have
    no due date to bucket."""
    entries = []
    for i in items:
        dues = []
        if i.warranty_expires and not i.lifetime_warranty:
            dues.append(("warranty", i.warranty_expires))
        if i.checked_out and i.checkout_due:
            dues.append(("checkoutDue", i.checkout_due))
        for kind, due in dues:
            bucket = _due_bucket(due, today)
            if bucket is None:
                continue
            entries.append({"id": i.id, "name": i.name, "kind": kind,
                            "due": due.date().isoformat(), "bucket": bucket})
    entries.sort(key=lambda e: e["due"])
    counts = {"expired": 0, "thisWeek": 0, "thisMonth": 0}
    for e in entries:
        counts[e["bucket"]] += 1
    return {"counts": counts, "items": entries}


def inventory_payload(db, group_id) -> dict:
    """Build the inventory report payload (summary + breakdowns + items) for one group."""
    group = db.session.get(Group, group_id)
    now = utcnow()
    items = _items(group_id)
    rows = [_row(i, group, now) for i in items]

    total_value = round(sum(r["lineValue"] for r in rows), 2)
    insured_value = round(sum(r["lineValue"] for r in rows if r["insured"]), 2)
    warranty = {"lifetime": 0, "active": 0, "expiring": 0, "expired": 0, "none": 0}
    for r in rows:
        warranty[r["warrantyStatus"]] += 1

    # The attention list: one row per item that needs the household's eye, built
    # from the same items the valuation above covers. Severity first, due date
    # within a level, so the top of the list is the most urgent gap.
    attention = [
        {
            "id": r["id"],
            "name": r["name"],
            "severity": r["severity"],
            "reasons": r["reasons"],
            "gap": r["gap"],
            "due": iso(r["due"]),
        }
        for r in _attention_rows(items, group, now)
    ]

    # Data-completeness gaps for the summary: per key fact, how many items lack
    # it and which ones. Aggregated from the rows' per-item flags (set by _row),
    # so the summary counts and the row flags can never disagree.
    missing = {f: {"count": 0, "items": []} for f in COMPLETENESS_FIELDS}
    for r in rows:
        for f in COMPLETENESS_FIELDS:
            if not r["completeness"][f]:
                missing[f]["count"] += 1
                missing[f]["items"].append(r["id"])

    # The needs-attention list: warranties and checkouts falling due, bucketed by
    # calendar urgency against the household's local today. Built from the same
    # items the valuation above covers, so scoping can never disagree.
    expiring = _expiring_section(items, today_local(group, now=now))

    return {
        "generatedAt": iso(now),
        "currency": group.currency,
        "summary": {
            "totalItems": len(rows),
            "totalValue": total_value,
            "insuredValue": insured_value,
            "uninsuredValue": round(total_value - insured_value, 2),
            "insuredCount": sum(1 for r in rows if r["insured"]),
            "warranty": warranty,
            "completeness": missing,
            "attention": attention,
        },
        "byLocation": _by("location", items),
        "byLabel": _by("labels", items),
        "expiring": expiring,
        "items": sorted(rows, key=lambda r: r["lineValue"], reverse=True),
    }


def digest_payload(db, group_id) -> dict:
    """The attention digest report: what needs attention right now, for one group.

    The digest itself — overdue lends, warranties expiring soon, items expired
    or expiring, overdue maintenance, consumables running low — is owned by
    :func:`app.services.alerts.alert_digest` and already consumed by the notifier
    dispatch and the HA summary sensor, so this report cannot disagree with them.
    The builder adds the report envelope (``generatedAt`` / ``currency``) and
    nothing else; the alert logic is not copied here.
    """
    group = db.session.get(Group, group_id)
    now = utcnow()
    digest = alert_digest(group_id, now=now)
    return {
        "generatedAt": iso(now),
        "currency": group.currency,
        "isEmpty": digest["isEmpty"],
        "counts": digest["counts"],
        "overdueCheckouts": digest["overdueCheckouts"],
        "warrantyExpiringSoon": digest["warrantyExpiringSoon"],
        # counts already carried expiringSoon; its rows (with their reasons)
        # ride along so the report's sections and counts agree.
        "expiringSoon": digest["expiringSoon"],
        "maintenanceOverdue": digest["maintenanceOverdue"],
        "text": digest["text"],
    }


# The key facts a completeness report looks at, in wire order: per-item flag
# plus the per-field missing count it feeds.
_COMPLETENESS_FIELDS = (
    ("hasValue", "Purchase value"),
    ("hasPhoto", "Photo"),
    ("hasLocation", "Location"),
    ("hasLabel", "Label"),
    ("hasWarranty", "Warranty"),
    ("hasPurchaseDate", "Purchase date"),
)


def _completeness(i) -> dict:
    """Which key facts an item carries: hasValue / hasPhoto / hasLocation / ..."""
    return {
        "hasValue": bool(i.purchase_price) and (i.quantity or 0) > 0,
        "hasPhoto": any(a.primary for a in i.attachments),
        "hasLocation": i.location is not None,
        "hasLabel": bool(i.labels),
        "hasWarranty": bool(i.lifetime_warranty or i.warranty_expires),
        "hasPurchaseDate": i.purchase_date is not None,
    }


def completeness_payload(db, group_id) -> dict:
    """The item data-completeness report: per-item flags plus per-field missing counts."""
    group = db.session.get(Group, group_id)
    now = utcnow()
    items = _items(group_id)
    rows = [_row(i, group, now) for i in items]

    flags = {i.id: _completeness(i) for i in items}
    missing_by_field: dict = {key: [] for key, _label in _COMPLETENESS_FIELDS}
    for i in items:
        for key, _label in _COMPLETENESS_FIELDS:
            if not flags[i.id][key]:
                missing_by_field[key].append(i)

    return {
        "generatedAt": iso(now),
        "currency": group.currency,
        "summary": {
            "totalItems": len(rows),
            "missing": {key: len(missing_by_field[key]) for key, _ in _COMPLETENESS_FIELDS},
        },
        "fields": [
            {
                "key": key,
                "label": label,
                "missing": len(missing_by_field[key]),
                "items": [{"id": i.id, "name": i.name} for i in missing_by_field[key]],
            }
            for key, label in _COMPLETENESS_FIELDS
        ],
        "items": [
            {**r, "missingFields": [k for k, _ in _COMPLETENESS_FIELDS if not flags[r["id"]][k]]}
            for r in rows
            if any(not flags[r["id"]][k] for k, _ in _COMPLETENESS_FIELDS)
        ],
    }


def stale_payload(db, group_id) -> dict:
    """The expiring/stale report: kept items whose warranty is expired or expiring.

    Time-driven half of the attention set: lifetime warranties never go stale,
    and everything past or inside ``_EXPIRING_SOON_DAYS`` of expiring is listed,
    soonest due date first (expired before expiring).
    """
    group = db.session.get(Group, group_id)
    now = utcnow()
    items = _items(group_id)
    rows = [_row(i, group, now) for i in items]

    stale = []
    for i in items:
        status = _warranty_status(i, group, now)
        if status not in ("expired", "expiring"):
            continue
        due = as_utc(i.warranty_expires) if i.warranty_expires else as_utc(now)
        stale.append((0 if status == "expired" else 1, due, i))
    stale.sort(key=lambda t: (t[0], t[1]))
    stale_rows = [_row(i, group, now) for _rank, _due, i in stale]

    warranty = {"lifetime": 0, "active": 0, "expiring": 0, "expired": 0, "none": 0}
    for r in rows:
        warranty[r["warrantyStatus"]] += 1

    return {
        "generatedAt": iso(now),
        "currency": group.currency,
        "summary": {
            "totalItems": len(rows),
            "staleCount": len(stale_rows),
            "warranty": warranty,
        },
        "items": stale_rows,
    }


REPORTS: list[ReportSpec] = [
    ReportSpec(
        id="inventory",
        title="Inventory valuation & insurance summary",
        build=inventory_payload,
        csv_columns=(
            "Name", "Location", "Labels", "Serial", "Purchased from",
            "Purchase date", "Purchase price", "Quantity", "Line value",
            "Insured", "Warranty",
        ),
    ),
    ReportSpec(
        id="attention",
        title="Attention digest",
        build=digest_payload,
    ),
    ReportSpec(
        id="completeness",
        title="Item data-completeness",
        build=completeness_payload,
    ),
    ReportSpec(
        id="stale",
        title="Expiring & stale items",
        build=stale_payload,
    ),
]
