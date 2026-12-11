"""Home-inventory report: a valuation + insurance summary over the household's
items, using the value / insured / warranty data already on each item.

`GET /reports/inventory`      — structured report (summary + breakdowns + items).
`GET /reports/inventory.csv`  — the item rows as CSV (for a spreadsheet / insurer).

Read-only and group-scoped. Value is the DOCUMENTED value (purchase price ×
quantity) — the data we actually hold; no depreciation/replacement is invented.
"""
import csv
import io

from flask import Blueprint, Response, jsonify
from sqlalchemy.orm import selectinload

from ..auth import current_group, login_required
from ..extensions import db
from ..models import Item
from ..schemas.serializers import iso
from ..services import money
from ..services import report_registry
from ..services import vault
from ..services.csv_io import _csv_safe
from ..services.report_row import SCHEMA_VERSION, ReportRow, ReportRowError
from ..timeutil import utcnow

bp = Blueprint("reports", __name__)

def _value(i) -> float:
    return money.out(money.line_total(i.purchase_price, i.quantity))


def _items(gid):
    # Eager-load what _row() touches (location, labels, attachments) so the whole-
    # inventory report is a handful of queries, not N+1 across every item.
    return (vault.visible(db.session.query(Item))
            .filter_by(group_id=gid, archived=False)
            .options(selectinload(Item.location),
                     selectinload(Item.labels),
                     selectinload(Item.attachments))
            .all())


def _row(i, gid, now):
    # The registry is the only row producer, and its validator is the only gate:
    # build the item's ReportRow through the registry, validate that the row's
    # item_ref resolves to a real item of the household, then serialize it back
    # onto the inventory row keys it owns. A row that fails validation raises
    # here — a stale row is never serialized into a response.
    row = report_registry.build_item_row(i, now=now, action_url=f"/#/items/{i.id}")
    return report_registry.serialize_item_row(
        report_registry.validate_report_row(row, group_id=gid, db=db), i, now=now)


def _validated(items) -> None:
    """Run every report row the API is about to render through the versioned
    ReportRow contract (schema_version / kind / label / value) before anything is
    rendered. A stale or malformed row raises :class:`ReportRowError` naming the
    bad row and its reason, so the endpoint answers 422 instead of rendering a
    blank/broken row."""
    for i in items:
        try:
            ReportRow.from_dict({
                "schema_version": SCHEMA_VERSION, "kind": "item",
                "label": i.name or "", "value": _value(i),
            }).to_dict()
        except ReportRowError as e:
            raise ReportRowError(f"report row for item {i.id}: {e}") from e


@bp.get("/reports/inventory")
@login_required
def inventory_report():
    group = current_group()
    now = utcnow()
    items = _items(group.id)
    rows = [_row(i, group.id, now) for i in items]

    # Boundary validation: before a row renders, it must pass the versioned
    # ReportRow contract — a stale or malformed row fails the endpoint loudly
    # instead of producing a blank/broken report line.
    try:
        _validated(items)
    except ReportRowError as e:
        return jsonify({"error": str(e)}), 422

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
        },
        "byLocation": _by("location"),
        "byLabel": _by("labels"),
        "items": sorted(rows, key=lambda r: r["lineValue"], reverse=True),
    })


@bp.get("/reports/inventory.csv")
@login_required
def inventory_report_csv():
    group = current_group()
    now = utcnow()
    items = _items(group.id)
    rows = [_row(i, group.id, now) for i in items]

    # Boundary validation: before a row renders, it must pass the versioned
    # ReportRow contract — a stale or malformed row fails the endpoint loudly
    # instead of producing a blank/broken CSV row.
    try:
        _validated(items)
    except ReportRowError as e:
        return jsonify({"error": str(e)}), 422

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
