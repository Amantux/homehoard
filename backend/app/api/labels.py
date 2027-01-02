from flask import Blueprint, jsonify, abort

from ..extensions import db
from ..models import Item, Label
from ..auth import login_required, current_group
from ..services import vault
from ._scoping import get_owned_or_404
from ._validation import list_limit, json_body
from ..schemas.serializers import label_out, label_summary

bp = Blueprint("labels", __name__)


def _get(label_id):
    label = get_owned_or_404(Label, label_id)
    return label


@bp.get("/labels")
@login_required
def list_labels():
    """Labels in this group (bare array). ``?limit=`` caps the result
    (1..1000; omitted = all, non-integer ignored). Ordered by name, id. Each has its ``itemCount``."""
    labels = (db.session.query(Label).filter_by(group_id=current_group().id)
              .order_by(Label.name, Label.id).limit(list_limit()).all())
    counts = _item_counts(current_group().id)
    return jsonify([{**label_summary(lbl), "itemCount": counts.get(lbl.id, 0)}
                    for lbl in labels])


def _item_counts(gid) -> dict:
    """Items per label id, as the Items page lists them for that label: no archived
    ones, and no hidden ones while the vault is locked."""
    q = vault.visible(db.session.query(Item).filter(Item.group_id == gid,
                                                    Item.archived.is_(False)))
    rows = (q.join(Item.labels).with_entities(Label.id, db.func.count(Item.id))
            .group_by(Label.id))
    return dict(rows.all())


def _owned_parent(parent_id):
    """A Label parentId in this group, or 404 — no cross-group nesting."""
    if not parent_id:
        return None
    row = db.session.get(Label, parent_id)
    if row is None or row.group_id != current_group().id:
        abort(404)
    return parent_id


@bp.post("/labels")
@login_required
def create_label():
    data = json_body()
    label = Label(
        name=data.get("name", ""),
        description=data.get("description", ""),
        color=data.get("color", ""),
        icon=data.get("icon", ""),
        parent_id=_owned_parent(data.get("parentId")),
        group_id=current_group().id,
    )
    db.session.add(label)
    db.session.commit()
    return jsonify(label_out(label)), 201


@bp.get("/labels/<label_id>")
@login_required
def get_label(label_id):
    return jsonify(label_out(_get(label_id)))


@bp.put("/labels/<label_id>")
@login_required
def update_label(label_id):
    label = _get(label_id)
    data = json_body()
    for field in ("name", "description", "color", "icon"):
        if field in data:
            setattr(label, field, data[field])
    if "parentId" in data:
        label.parent_id = _owned_parent(data["parentId"])
    db.session.commit()
    return jsonify(label_out(label))


@bp.delete("/labels/<label_id>")
@login_required
def delete_label(label_id):
    db.session.delete(_get(label_id))
    db.session.commit()
    return "", 204
