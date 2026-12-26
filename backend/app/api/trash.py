"""The Trash: see what was deleted, put it back, or delete it for good.

Any member may, as any member may delete. A read-only API key may only look (central, in
auth.enforce_read_only). An entry of a hidden item answers as an absent one while the vault
is locked."""
from datetime import timedelta

from flask import Blueprint, abort, jsonify
from sqlalchemy.orm import defer, joinedload

from ..auth import current_group, login_required
from ..extensions import db
from ..models import TrashEntry
from ..schemas.serializers import iso
from ..services import thumbnails, trash
from ._validation import json_body

bp = Blueprint("trash", __name__)

# On the 204 of a delete, so the app can offer Undo: the body stays empty, as it was.
TRASH_ID_HEADER = "X-HomeHoard-Trash-Id"


def trashed(moved):
    """Commit a move to the Trash and answer the DELETE. None: it was already gone."""
    if moved is None:
        db.session.rollback()
        abort(404)
    entry, paths = moved
    db.session.commit()
    trash_id = entry.id
    thumbnails.unlink_files(paths)  # of entries pushed out, after the commit
    return "", 204, {TRASH_ID_HEADER: trash_id}


def _entry_or_404(trash_id) -> TrashEntry:
    entry = trash.entries(current_group().id).filter(TrashEntry.id == trash_id).first()
    if entry is None:
        abort(404)
    return entry


def _out(e):
    return {"id": e.id, "kind": e.kind, "name": e.name,
            "hidden": bool(e.hidden), "deletedAt": iso(e.deleted_at),
            "expiresAt": iso(e.deleted_at + timedelta(days=trash.RETENTION_DAYS)),
            "deletedBy": e.deleted_by.name if e.deleted_by else None}


@bp.get("/trash")
@login_required
def list_trash():
    rows = trash.entries(current_group().id).options(
        defer(TrashEntry.payload), joinedload(TrashEntry.deleted_by)).all()
    return jsonify({"items": [_out(e) for e in rows], "total": len(rows),
                    "retentionDays": trash.RETENTION_DAYS, "maxEntries": trash.MAX_ENTRIES})


@bp.post("/trash/<trash_id>/restore")
@login_required
def restore(trash_id):
    """Put it back with the ids it had. ``notices`` say, in sentences for the user, what
    could not be put back as it was."""
    entry = _entry_or_404(trash_id)
    name = entry.name
    try:
        done = trash.restore(entry)
        if done is None:             # another request had it first
            db.session.rollback()
            abort(404)
        db.session.commit()
    except trash.RestoreConflict as exc:
        # Our own exception: every message is a sentence written for the user.
        db.session.rollback()
        return jsonify({"error": str(exc)}), 409
    return jsonify({**done, "name": name})


@bp.delete("/trash/<trash_id>")
@login_required
def delete_for_good(trash_id):
    count, paths = trash.destroy([_entry_or_404(trash_id)])
    db.session.commit()
    if not count:
        abort(404)
    thumbnails.unlink_files(paths)
    return "", 204


@bp.post("/trash/empty")
@login_required
def empty():
    """Two steps, like every delete for good: without ``{"confirm": true}`` it only counts.
    The confirm repeats the count, so what goes is what was agreed to."""
    data = json_body()
    found = trash.entries(current_group().id).all()
    if data.get("confirm") is not True:
        return jsonify({"willDelete": len(found), "confirmed": False})
    if type(data.get("willDelete")) is not int:      # True is an int too
        return jsonify({"error": "Send willDelete with the count from the preview."}), 422
    if data["willDelete"] != len(found):
        return jsonify({"error": "Nothing was deleted, because the Trash changed. Look at the "
                                 "Trash, then try again.", "willDelete": len(found)}), 409
    count, paths = trash.destroy(found)
    db.session.commit()
    thumbnails.unlink_files(paths)
    return jsonify({"deleted": count, "confirmed": True})
