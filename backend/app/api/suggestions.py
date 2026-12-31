"""AI suggestion review queue: list pending categorize/cluster proposals, and
accept (apply) or reject them. Accept/reject decisions become few-shot examples
for later tooling runs. Group-scoped."""
import json

from flask import Blueprint, abort, jsonify, request
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import AiSuggestion, Item
from ..auth import login_required, current_group
from ..services import vault
from ..services.tooling import apply_suggestion, reject_suggestion
from ..timeutil import iso_utc
from ._scoping import get_owned_or_404

bp = Blueprint("suggestions", __name__)


def _out(s, names=None) -> dict:
    """Serialize a suggestion. ``names`` is an id→member map used to resolve cluster
    members without a per-row query (see list_suggestions)."""
    d = {
        "id": s.id, "kind": s.kind, "status": s.status, "label": s.label,
        "confidence": s.confidence, "rationale": s.rationale,
        "createdAt": iso_utc(s.created_at),
    }
    if s.kind == "categorize":
        d["item"] = {"id": s.item.id, "name": s.item.name,
                     "hidden": bool(s.item.hidden)} if s.item else None
    else:
        ids = (json.loads(s.payload) if s.payload else {}).get("itemIds", [])
        names = names if names is not None else _member_names(ids, s.group_id)
        d["members"] = [names[i] for i in ids if i in names]
    return d


def _member_names(ids, gid) -> dict:
    if not ids:
        return {}
    rows = (db.session.query(Item.id, Item.name, Item.hidden)
            .filter(Item.group_id == gid, Item.id.in_(ids)).all())
    return {id_: {"id": id_, "name": name, "hidden": bool(hidden)} for id_, name, hidden in rows}


def _get(sugg_id) -> AiSuggestion:
    s = get_owned_or_404(AiSuggestion, sugg_id)
    # Skipped whole, cluster or not: accepting one would write to an item the caller
    # may not see.
    if vault.about_hidden(s, vault.hidden_ids(s.group_id)):
        abort(404)
    return s


@bp.get("/suggestions")
@login_required
def list_suggestions():
    """The review queue. ?kind=categorize|cluster and ?status=pending|accepted|rejected
    (default pending), newest first."""
    gid = current_group().id
    q = (db.session.query(AiSuggestion)
         .options(selectinload(AiSuggestion.item))  # avoid per-row item lazy-load
         .filter(AiSuggestion.group_id == gid))
    kind = request.args.get("kind")
    if kind:
        q = q.filter(AiSuggestion.kind == kind)
    q = q.filter(AiSuggestion.status == request.args.get("status", "pending"))
    hidden = vault.hidden_ids(gid)
    rows = [s for s in q.order_by(AiSuggestion.created_at.desc()).limit(200).all()
            if not vault.about_hidden(s, hidden)]
    # Batch-resolve every cluster row's member names in one query, not per row.
    ids = [i for s in rows if s.kind == "cluster"
           for i in (json.loads(s.payload) if s.payload else {}).get("itemIds", [])]
    names = _member_names(ids, gid)
    return jsonify({"items": [_out(s, names) for s in rows]})


@bp.post("/suggestions/<sugg_id>/accept")
@login_required
def accept(sugg_id):
    s = _get(sugg_id)
    if s.status != "pending":
        return jsonify({"error": "This suggestion is already accepted or rejected."}), 409
    return jsonify(apply_suggestion(s))


@bp.post("/suggestions/<sugg_id>/reject")
@login_required
def reject(sugg_id):
    s = _get(sugg_id)
    if s.status != "pending":
        return jsonify({"error": "This suggestion is already accepted or rejected."}), 409
    reject_suggestion(s)
    return jsonify({"rejected": True})
