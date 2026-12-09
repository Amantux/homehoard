"""Home-inventory report: a valuation + insurance summary over the household's
items, using the value / insured / warranty data already on each item.

`GET /reports/inventory`      — structured report (summary + breakdowns + items).
`GET /reports/inventory.csv`  — the item rows as CSV (for a spreadsheet / insurer).

Read-only and group-scoped. Value is the DOCUMENTED value (purchase price ×
quantity) — the data we actually hold; no depreciation/replacement is invented.
"""
import csv
import io
from datetime import timedelta

from flask import Blueprint, Response, jsonify
from sqlalchemy.orm import selectinload

from ..auth import current_group, login_required
from ..extensions import db
from ..models import Item
from ..schemas.serializers import iso
from ..schemas.serializers import num
from ..timeutil import as_utc, utcnow
from ..services.csv_io import _csv_safe
from ..services import money
from ..services import reasons
from ..services import vault
from ..services.completeness import COMPLETENESS_FIELDS, completeness_flags

bp = Blueprint("reports", __name__)

_EXPIRING_SOON_DAYS = 60


def _value(i) -> float:
    return money.out(money.line_total(i.purchase_price, i.quantity))


def _warranty_status(i, now) -> tuple[str, dict | None]:
    """(status, reason) for one item: status is one of lifetime, active,
    expiring, expired, none.

    The reason is built in the same branch that set the status, from the same
    values that drove it: expiring rows carry warranty_expiring_soon (the
    window and the item's expiry date), expired rows carry warranty_expired
    (the expiry date). The other statuses carry no reason — this report lists
    every item, so there is no selection rule to report for them.
    """
    if i.lifetime_warranty:
        return "lifetime", None
    if not i.warranty_expires:
        return "none", None
    if as_utc(i.warranty_expires) < now:
        return "expired", reasons.make_reason(
            reasons.WARRANTY_EXPIRED,
            expires=i.warranty_expires.date().isoformat())
    if as_utc(i.warranty_expires) < now + timedelta(days=_EXPIRING_SOON_DAYS):
        return "expiring", reasons.make_reason(
            reasons.WARRANTY_EXPIRING_SOON,
            days=_EXPIRING_SOON_DAYS,
            expires=i.warranty_expires.date().isoformat())
    return "active", None


def _items(gid):
    # Eager-load what _row() touches (location, labels, attachments) so the whole-
    # inventory report is a handful of queries, not N+1 across every item.
    return (vault.visible(db.session.query(Item))
            .filter_by(group_id=gid, archived=False)
            .options(selectinload(Item.location),
                     selectinload(Item.labels),
                     selectinload(Item.attachments))
            .all())


def _row(i, now):
    status, reason = _warranty_status(i, now)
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
    if reason is not None:
        # Optional, present only on warranty-flagged rows; built in
        # _warranty_status() from the very values that set the flag.
        r["reason"] = reason
    # Data-completeness: which key facts this item actually has. Derived from the
    # item itself so the flags and the row can never disagree, and so _row stays
    # the single owner of the per-item shape.
    r["completeness"] = completeness_flags(i)
    return r


@bp.get("/reports/inventory")
@login_required
def inventory_report():
    group = current_group()
    now = utcnow()
    items = _items(group.id)
    rows = [_row(i, now) for i in items]

    total_value = round(sum(r["lineValue"] for r in rows), 2)
    insured_value = round(sum(r["lineValue"] for r in rows if r["insured"]), 2)
    warranty = {"lifetime": 0, "active": 0, "expiring": 0, "expired": 0, "none": 0}
    for r in rows:
        warranty[r["warrantyStatus"]] += 1

    def _by(attr_name):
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

    # Per-field missing counts over the group-scoped rows, plus the items missing each.
    missing = {f: {"count": 0, "items": []} for f in COMPLETENESS_FIELDS}
    for r in rows:
        for f in COMPLETENESS_FIELDS:
            if not r["completeness"][f]:
                missing[f]["count"] += 1
                missing[f]["items"].append(r["id"])

    return jsonify({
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
        },
        "byLocation": _by("location"),
        "byLabel": _by("labels"),
        "items": sorted(rows, key=lambda r: r["lineValue"], reverse=True),
    })


@bp.get("/reports/inventory.csv")
@login_required
def inventory_report_csv():
    now = utcnow()
    rows = [_row(i, now) for i in _items(current_group().id)]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Name", "Location", "Labels", "Serial", "Purchased from",
                "Purchase date", "Purchase price", "Quantity", "Line value",
                "Insured", "Warranty"])
    for r in sorted(rows, key=lambda r: r["lineValue"], reverse=True):
        # Neutralize spreadsheet formula injection on the free-text cells (CWE-1236).
        w.writerow([_csv_safe(r["name"]), _csv_safe(r["location"]),
                    _csv_safe("; ".join(r["labels"])), _csv_safe(r["serialNumber"]),
                    _csv_safe(r["purchaseFrom"]), r["purchaseDate"] or "",
                    r["purchasePrice"], r["quantity"], r["lineValue"],
                    "yes" if r["insured"] else "no", r["warrantyStatus"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition":
                             'attachment; filename="homehoard-inventory-report.csv"'})
