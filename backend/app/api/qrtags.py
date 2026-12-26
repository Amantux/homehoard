"""Multiple QR codes per item, bin, or location.

Each :class:`QrTag` has a short unique token. The QR image encodes a scan URL
(``<app>/#/t/<token>``) that the SPA resolves and redirects to the target.

URL building is Home Assistant ingress aware: HA sets the ``X-Ingress-Path``
header with the add-on's base path, which we honor so printed codes work when
the app is reached through ingress.
"""
import io

from flask import Blueprint, request, jsonify, abort, send_file

from ..extensions import db
from ..models import QrTag, Item, Bin, Location, KINDS
from ..auth import login_required, current_group
from ._scoping import get_owned_or_404
from ._validation import json_body
from ..schemas.serializers import qrtag_out
from ..services import vault

bp = Blueprint("qrtags", __name__)


def _base_url() -> str:
    """Best-effort external base URL, honoring proxy / ingress headers."""
    forwarded_proto = request.headers.get("X-Forwarded-Proto")
    forwarded_host = request.headers.get("X-Forwarded-Host")
    scheme = forwarded_proto or request.scheme
    host = forwarded_host or request.host
    # Home Assistant ingress base path (e.g. /api/hassio_ingress/<token>).
    ingress = request.headers.get("X-Ingress-Path", "").rstrip("/")
    return f"{scheme}://{host}{ingress}"


def scan_url(token: str) -> str:
    return f"{_base_url()}/#/t/{token}"


def _target_or_404(kind: str, target_id: str):
    model = {"item": Item, "bin": Bin, "location": Location}[kind]
    obj = db.session.get(model, target_id)
    if not obj or obj.group_id != current_group().id:
        abort(404, description="target not found")
    # Knowing a hidden item's id is not authorisation, and accepting the write
    # would confirm the item exists (same rule as adding one to a bin).
    if kind == "item" and not vault.readable(obj):
        abort(404, description="target not found")
    return obj


def _get_tag(tag_id) -> QrTag:
    """By-id loader for get / delete / image. A tag on a hidden item is
    indistinguishable from an absent one while the vault is locked."""
    tag = get_owned_or_404(QrTag, tag_id)
    if not vault.readable_tag(tag):
        abort(404)
    return tag


def code_taken_error(code: str, own_item_id: str | None = None) -> str | None:
    """Why this household cannot link ``code`` again, naming the record that has it,
    or None when it is free. A code is taken by a linked tag or by the Barcode field of
    an item, other than ``own_item_id``: a scan finds both. Asks the vault for each, so
    a hidden item is never named and its code reads as free while the vault is locked."""
    gid = current_group().id
    tags = vault.readable_tags(gid, code)
    if tags:
        kind, holder = tags[0].kind, tags[0].target
        if holder is None:
            return "This code is already linked to something else. Use a different code."
    else:
        kind = "item"
        holder = (vault.visible(db.session.query(Item))
                  .filter(Item.group_id == gid, Item.barcode == code, Item.id != (own_item_id or ""))
                  .order_by(Item.created_at, Item.id).first())
        if holder is None:
            return None
    return (f"This code is already linked to the {kind} “{holder.name}”. "
            "Use a different code, or remove it there first.")


@bp.get("/qr-tags")
@login_required
def list_tags():
    q = db.session.query(QrTag).filter_by(group_id=current_group().id)
    kind = request.args.get("kind")
    target_id = request.args.get("targetId")
    if kind and target_id:
        col = {"item": QrTag.item_id, "bin": QrTag.bin_id,
               "location": QrTag.location_id}.get(kind)
        if col is None:
            return jsonify({"error": "kind must be item, bin or location."}), 422
        q = q.filter(QrTag.kind == kind, col == target_id)
    return jsonify([qrtag_out(t, scan_url(t.token)) for t in q.all()
                    if vault.readable_tag(t)])


@bp.post("/qr-tags")
@login_required
def create_tag():
    data = json_body()
    kind = data.get("kind")
    target_id = data.get("targetId")
    if kind not in KINDS or not target_id:
        return jsonify({"error": "Send kind (item, bin or location) and targetId."}), 422
    _target_or_404(kind, target_id)

    source = data.get("source", "generated")
    tag = QrTag(
        kind=kind,
        description=data.get("description", ""),
        group_id=current_group().id,
        source=source,
    )
    setattr(tag, f"{kind}_id", target_id)

    if source == "external":
        # Register the user's own QR/barcode value.
        value = (data.get("code") or "").strip()
        if not value:
            return jsonify({"error": "Enter the code of the external tag."}), 422
        # A hidden item's code reads as free while locked: a scan calls it unknown, so
        # a refusal could only mean something hidden holds it. Its token stays generated
        # for the same reason: tokens are unique across every household, so one that was
        # the code would clash, or come back different, whenever anyone else holds it.
        taken = code_taken_error(value, target_id if kind == "item" else None)
        if taken:
            return jsonify({"error": taken}), 409
        tag.code = value
        tag.code_format = data.get("codeFormat", "barcode")
    else:
        # HomeHoard-generated QR: token doubles as the code.
        tag.code = tag.token
        tag.code_format = "qr"

    db.session.add(tag)
    db.session.commit()
    return jsonify(qrtag_out(tag, scan_url(tag.token))), 201


@bp.get("/qr-tags/<tag_id>")
@login_required
def get_tag(tag_id):
    tag = _get_tag(tag_id)
    return jsonify(qrtag_out(tag, scan_url(tag.token)))


@bp.delete("/qr-tags/<tag_id>")
@login_required
def delete_tag(tag_id):
    db.session.delete(_get_tag(tag_id))
    db.session.commit()
    return "", 204


@bp.get("/qr-tags/<tag_id>/image")
@login_required
def tag_image(tag_id):
    import qrcode

    tag = _get_tag(tag_id)
    img = qrcode.make(scan_url(tag.token))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png",
                     download_name=f"qr-{tag.token}.png")


@bp.get("/qr-tags/resolve/<path:value>")
@login_required
def resolve(value):
    """Resolve a scanned value to its target so the SPA can navigate to it.

    Matches either a HomeHoard-generated token or a user-registered external
    code (barcode / own QR payload). If the scanned value is a full HomeHoard
    scan URL, the caller should pass just the token portion.
    """
    tags = vault.readable_tags(current_group().id, value)
    if not tags:
        return jsonify({"error": "not found", "code": value}), 404
    return jsonify(qrtag_out(tags[0], scan_url(tags[0].token)))
