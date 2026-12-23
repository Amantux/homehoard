"""Stocktake sessions: count a location or bin, then apply the counts.

Thin layer over services/stocktakes.py — parse, scope, render. The
invariants (one open session per group, the vault-aware expected set, the
guarded apply) live in the service; a StocktakeConflict it raises IS its 409
(the central error handler renders it), so there is no try/except here.
"""
import re

from flask import Blueprint, Response, abort, jsonify

from ..auth import current_group, login_required
from ..extensions import db
from ..models import Bin, Location, StocktakeSession
from ..schemas.serializers import iso
from ..services import stocktakes
from ._scoping import get_owned_or_404
from ._validation import json_body, list_limit
from .items import _require_owned, _validate_quantity
from .lookup import item_for_code

bp = Blueprint("stocktakes", __name__)

# A scanned value is a product barcode (items.py's grammar) or a HomeHoard QR
# token, which ``QrTag.token`` draws from the URL-safe base64 alphabet — "_" is
# legal there and not in a barcode. So the gate admits both; anything else is
# refused without a lookup, with the same error a malformed barcode gets.
# (An empty code is refused here rather than falling through to
# item_for_code: every item without a barcode stores "", so it would resolve.)
_SCAN_RE = re.compile(r"[0-9A-Za-z_-]{1,64}")


def _session(stocktake_id):
    """The session, 404 if absent or another group's (IDOR: a foreign id is
    indistinguishable from an absent one). Checked before the body on every
    route, so a cross-group probe can never reach validation."""
    return get_owned_or_404(StocktakeSession, stocktake_id)


def _scope(gid, data):
    """Resolve locationId/binId to exactly one in-group scope id (the XOR the
    model allows), or 422. A foreign id is a 404 — it names another group's
    row, and confirming its existence would be the leak."""
    location_id = _require_owned(Location, data.get("locationId"), gid)
    bin_id = _require_owned(Bin, data.get("binId"), gid)
    if bool(location_id) == bool(bin_id):
        abort(422, description="a stocktake is scoped to exactly one of "
                               "locationId or binId — not both, not neither")
    return location_id, bin_id


@bp.get("/stocktakes")
@login_required
def list_stocktakes():
    """The group's sessions, newest first — a refreshed UI finds the open one
    here and resumes it. Progress lives on the session route, not here."""
    gid = current_group().id
    q = db.session.query(StocktakeSession).filter_by(group_id=gid)
    limit = list_limit()
    if limit:
        q = q.limit(limit)
    sessions = q.order_by(StocktakeSession.started_at.desc(),
                          StocktakeSession.id.desc()).all()
    return jsonify({"sessions": [
        {"id": s.id, "status": s.status, "scope": stocktakes.scope_out(s),
         "startedAt": iso(s.started_at), "finishedAt": iso(s.finished_at)}
        for s in sessions],
        "total": len(sessions)})


@bp.post("/stocktakes")
@login_required
def start_stocktake():
    """Start a session scoped to exactly one location or bin. One open session
    per group: a second start while one is open is a 409."""
    gid = current_group().id
    data = json_body()
    location_id, bin_id = _scope(gid, data)
    session = stocktakes.start(gid, location_id, bin_id)
    return jsonify(stocktakes.progress(session)), 201


@bp.get("/stocktakes/<stocktake_id>")
@login_required
def get_stocktake(stocktake_id):
    """Progress: expected vs found vs missing vs not-yet-scanned, plus the
    discrepancy diff (counted vs recorded per item)."""
    return jsonify(stocktakes.progress(_session(stocktake_id)))


@bp.post("/stocktakes/<stocktake_id>/entries")
@login_required
def record_entry(stocktake_id):
    """Record one scanned item: found (optionally with a counted quantity) or
    missing. Re-scanning an item updates its entry.

    The code resolves through the same paths as /barcode/<code> — a registered
    item tag (the qrtags.resolve token/code match), else a product barcode
    carried by an item (lookup.item_for_code) — and must name an item in this
    session's expected set. The value gate is a barcode OR a QR-token shape: a
    generated tag's token is URL-safe base64 (it may contain ``_``, which the
    barcode grammar items.py enforces does not), so the barcode grammar alone
    would refuse a validly printed tag. Anything that is malformed or resolves
    to no in-scope item gets the same error items.py gives a malformed barcode.
    A hidden item is outside the expected set while the vault is locked, so it
    can never be recorded here."""
    session = _session(stocktake_id)
    stocktakes.require_open(session)
    data = json_body()
    code = str(data.get("code") or "").strip()
    if not _SCAN_RE.fullmatch(code):
        return jsonify({"error": "invalid barcode"}), 400
    outcome = data.get("outcome")
    if outcome not in stocktakes.OUTCOMES:
        abort(422, description="outcome must be 'found' or 'missing'")
    qdata = {"quantity": data.get("countedQuantity")}
    _validate_quantity(qdata)  # rejects negative/NaN/Infinity/>3dp like the item form
    counted = qdata.get("quantity")
    item = item_for_code(current_group().id, code)
    if item is None or item.id not in {i.id for i in
                                       stocktakes.expected_items(session)}:
        # An unresolvable code and a code naming an item that isn't here are
        # the same fact to the counter: same error as a malformed code.
        return jsonify({"error": "invalid barcode"}), 400
    stocktakes.record(session, item, outcome, counted)
    return jsonify(stocktakes.progress(session))


@bp.post("/stocktakes/<stocktake_id>/apply")
@login_required
def apply_stocktake(stocktake_id):
    """Write the counted quantities through the item write path, then close
    the session (status=applied, finished_at). A null count or a missing
    outcome never writes — in particular never zeroes the item."""
    session = _session(stocktake_id)
    stocktakes.apply(session)
    return jsonify(stocktakes.progress(session))


@bp.post("/stocktakes/<stocktake_id>/cancel")
@login_required
def cancel_stocktake(stocktake_id):
    """Close the session without writing any quantity."""
    session = _session(stocktake_id)
    stocktakes.cancel(session)
    return jsonify(stocktakes.progress(session))


@bp.get("/stocktakes/<stocktake_id>/export.csv")
@login_required
def export_stocktake(stocktake_id):
    """The applied session's count as an HB.* CSV sheet (the csv_io header
    discipline), for a spreadsheet or a paper file. The applied-only rule
    lives in the service, like every other stocktake state rejection: a
    non-applied session is a 409, not a route-level check."""
    session = _session(stocktake_id)
    return Response(stocktakes.export_csv(session), mimetype="text/csv",
                    headers={"Content-Disposition":
                             f'attachment; filename="stocktake-{session.id}.csv"'})