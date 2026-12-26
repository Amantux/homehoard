"""Household reports over the items: value, insurance, warranties, gaps.

`GET /reports`           — index of the registered reports (id, title, description).
`GET /reports/<id>`      — one registered report.
`GET /reports/<id>.csv`  — its table as CSV (for a spreadsheet / insurer).

`?location=<id>` (with its sub-locations) and `?label=<id>` narrow a filterable
report. An unknown id, and one of another household, is a 404: a report never
silently covers more than the caller asked for. `?missing=<gap>` keeps, in the report
about missing information, the items that lack that one fact.

Read-only and group-scoped. Value is the DOCUMENTED value (purchase price ×
quantity) — the data we actually hold; no depreciation/replacement is invented.

Payload construction, valuation, warranty and group scoping are registered per
report in :mod:`app.api.reports_registry`; this module is the HTTP layer.
"""
import csv
import io

from flask import Blueprint, Response, abort, jsonify, request

from ..auth import current_group, login_required
from ..extensions import db
from ..models import Label, Location
from ..services.completeness import normalize_gap
from ..services.csv_io import _csv_safe
from .lookup import location_path_str
from .reports_registry import REPORTS, ReportSpec, Scope, location_scope

bp = Blueprint("reports", __name__)


def _spec(report_id: str) -> ReportSpec:
    for spec in REPORTS:
        if spec.id == report_id:
            return spec
    abort(404, description=f"Unknown report: {report_id}")


def _refuse(message, status):
    response = jsonify({"error": message})
    response.status_code = status
    abort(response)


def _owned(model, id_, noun):
    row = db.session.get(model, id_)
    if row is None or row.group_id != current_group().id:
        _refuse(f"This {noun} was deleted or never existed. Clear the {noun} filter.", 404)
    return row


def _build(spec):
    """(payload, filters) for this request; ``filters`` names what narrowed it."""
    location_id = request.args.get("location") or None
    label_id = request.args.get("label") or None
    missing = request.args.get("missing") or None
    gid = current_group().id
    if not (location_id or label_id or missing):
        return spec.build(db, gid), {}
    if not spec.filterable:
        _refuse("This report has no location or label filter.", 422)
    gap = normalize_gap(missing)
    if missing and not (spec.by_gap and gap):
        _refuse("This report has no such filter for missing information.", 422)
    filters, location_ids = {}, None
    if location_id:
        loc = _owned(Location, location_id, "location")
        location_ids = location_scope(loc)
        filters["location"] = {"id": loc.id, "name": location_path_str(loc)}
    if label_id:
        label = _owned(Label, label_id, "label")
        filters["label"] = {"id": label.id, "name": label.name}
    if gap:
        filters["missing"] = {"id": gap}
    return spec.build(db, gid, Scope(location_ids, label_id, gap)), filters


def _json(spec):
    payload, filters = _build(spec)
    payload |= {"title": spec.title, "description": spec.description,
                "filterable": spec.filterable, "filters": filters}
    if spec.id != "inventory":
        # The inventory report has its own page over `items`; the others are drawn
        # from their table.
        payload["columns"] = [{"key": c.key, "label": c.label, "kind": c.kind}
                              for c in spec.columns]
        payload["rows"] = [{"itemId": r["itemId"], "hidden": r["hidden"],
                            **{c.key: r[c.key] for c in spec.columns}}
                           for r in spec.rows(payload)]
    return jsonify(payload)


def _cell(value, kind):
    if kind == "bool":
        return "yes" if value else "no"
    if kind in ("money", "number"):
        return value
    # Neutralize spreadsheet formula injection on every other cell (CWE-1236).
    return _csv_safe("; ".join(value) if kind == "list" else value)


def _csv(spec):
    payload, _filters = _build(spec)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(spec.csv_columns)
    for r in spec.rows(payload):
        w.writerow([_cell(r[c.key], c.kind) for c in spec.columns])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition":
                             f'attachment; filename="homehoard-{spec.id}-report.csv"'})


@bp.get("/reports")
@login_required
def reports_index():
    """Index of the registered reports, in registry order."""
    return jsonify([{"id": spec.id, "title": spec.title, "description": spec.description}
                    for spec in REPORTS])


@bp.get("/reports/<report_id>")
@login_required
def report(report_id):
    """One registered report by id, or 404 when the id is not registered."""
    return _json(_spec(report_id))


@bp.get("/reports/<report_id>.csv")
@login_required
def report_csv(report_id):
    return _csv(_spec(report_id))
