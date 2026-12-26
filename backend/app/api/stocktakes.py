"""Stocktake: count a location or a bin, review the differences, apply them.
Parse, scope and render only; the rules are in services/stocktakes.py."""
from flask import Blueprint, abort, jsonify
from sqlalchemy.orm import joinedload

from ..auth import current_group, login_required
from ..extensions import db
from ..models import Bin, Location, Stocktake
from ..schemas.serializers import iso
from ..services import stocktakes
from ..utils_validation import QTY_TOO_LARGE, quantity_too_large, to_quantity
from ._scoping import get_owned_or_404
from ._validation import abort_fields, json_body
from .lookup import location_path_str

bp = Blueprint("stocktakes", __name__)


def _get(stocktake_id) -> Stocktake:
    return get_owned_or_404(Stocktake, stocktake_id)


def _summary(s) -> dict:
    place = s.bin or s.location
    parent = s.bin.location if s.bin else s.location.parent
    return {"id": s.id, "status": s.status, "startedAt": iso(s.created_at),
            "finishedAt": iso(s.finished_at),
            "place": {"kind": "bin" if s.bin else "location", "id": place.id,
                      "name": place.name, "path": location_path_str(parent)}}


def _out(s) -> dict:
    out = _summary(s) | stocktakes.progress(s)
    # A location's count covers its bins, not its sub-locations: the page names them.
    subs = sorted(s.location.children, key=lambda c: c.name.lower()) if s.location else []
    out["place"]["subLocations"] = [{"id": c.id, "name": c.name} for c in subs]
    return out


@bp.get("/stocktakes")
@login_required
def list_stocktakes():
    """The household's open counts, then its recently applied ones."""
    rows = (db.session.query(Stocktake).filter_by(group_id=current_group().id)
            .options(joinedload(Stocktake.bin))
            .order_by(Stocktake.created_at.desc(), Stocktake.id).all())
    # Held so every place's path is walked in memory, not one query per step.
    _places = db.session.query(Location).filter_by(group_id=current_group().id).all()  # noqa: F841
    counted = stocktakes.counted_lines(rows)
    out = [_summary(s) | {"counted": counted.get(s.id, 0)} for s in rows]
    return jsonify({"open": [s for s in out if s["status"] == "open"],
                    "applied": sorted((s for s in out if s["status"] == "applied"),
                                      key=lambda s: s["finishedAt"], reverse=True)})


@bp.post("/stocktakes")
@login_required
def start_stocktake():
    """Start counting a place: {locationId} or {binId}. 200 with the count already
    open there, if there is one; 201 for a new one."""
    data = json_body()
    location_id, bin_id = data.get("locationId"), data.get("binId")
    if bool(location_id) == bool(bin_id):
        abort_fields({"locationId": "Select one location or one bin."},
                     "Select one location or one bin to count")
    model, place_id = (Bin, bin_id) if bin_id else (Location, location_id)
    if not _is_id(place_id):
        abort(404)
    get_owned_or_404(model, place_id)
    s, created = stocktakes.start(current_group().id, location_id=location_id or None,
                                  bin_id=bin_id or None)
    return jsonify(_out(s)), 201 if created else 200


@bp.get("/stocktakes/<stocktake_id>")
@login_required
def get_stocktake(stocktake_id):
    return jsonify(_out(_get(stocktake_id)))


def _is_id(value) -> bool:
    """A NUL or a non-string would reach the database driver as an error."""
    return isinstance(value, str) and value.isprintable()


@bp.post("/stocktakes/<stocktake_id>/lines")
@login_required
def count_row(stocktake_id):
    """Count one placement: {holdingId, recorded, outcome}, recorded being the
    quantity the page showed and outcome found, missing or quantity (with {quantity}:
    how many are really there). 409 if the record no longer says `recorded`. Returns the line alone;
    the page already has the row."""
    s = _get(stocktake_id)
    data = json_body()
    outcome = data.get("outcome")
    if outcome not in ("found", "missing", "quantity"):
        abort_fields({"outcome": "Use found, missing or quantity."},
                     "outcome must be found, missing or quantity")
    counted = {"found": None, "missing": to_quantity(0)}.get(outcome)
    if outcome == "quantity":
        if quantity_too_large(data.get("quantity")):
            abort_fields({"quantity": QTY_TOO_LARGE}, QTY_TOO_LARGE)
        counted = to_quantity(data.get("quantity"))
        if counted is None or counted < 0:
            abort_fields({"quantity": "Enter 0 or more, with at most 3 decimal places."},
                         "quantity must be 0 or more, with at most 3 decimal places")
    seen = to_quantity(data.get("recorded"))
    if seen is None:
        abort_fields({"recorded": "Send the quantity shown when this was counted."},
                     "recorded must be the quantity shown when this was counted")
    line = (stocktakes.record(s, data["holdingId"], seen, counted)
            if _is_id(data.get("holdingId")) else None)
    if line is None:
        return jsonify({"error": stocktakes.NOT_IN_COUNT}), 404
    return jsonify(stocktakes.line_out(line))


@bp.delete("/stocktakes/<stocktake_id>/lines/<line_id>")
@login_required
def clear_row(stocktake_id, line_id):
    """Take one count back: the row is not counted again."""
    if not stocktakes.clear_line(_get(stocktake_id), line_id):
        abort(404)
    return "", 204


@bp.post("/stocktakes/<stocktake_id>/apply")
@login_required
def apply_stocktake(stocktake_id):
    """Put the counted quantities on record: all of them, or none. {revision} is the
    one the reviewed GET returned. 409 with `conflicts` when stock changed since it
    was counted, and 409 when the list of changes isn't the one reviewed."""
    s = _get(stocktake_id)
    revision = json_body().get("revision")
    if not isinstance(revision, str):
        abort_fields({"revision": "Review the changes first."},
                     "Send the revision from the review that you are applying")
    conflicts = stocktakes.apply(s, revision)
    if conflicts:
        return jsonify({"error": "Stock changed since you counted. Nothing was applied. "
                                 "Count those items again.", "conflicts": conflicts}), 409
    return jsonify(_out(s))


@bp.delete("/stocktakes/<stocktake_id>")
@login_required
def discard_stocktake(stocktake_id):
    """Throw an open count away. No quantity changes."""
    stocktakes.discard(_get(stocktake_id))
    return "", 204
