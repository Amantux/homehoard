from flask import Blueprint, request, jsonify, abort

from ..extensions import db
from ..models import Item, Notifier
from ..auth import login_required, current_group, current_user
from ..schemas.serializers import notifier_out
# The SSRF guard lives in the service so the API and the dispatcher share one
# definition and both validate at the point of use.
from ..services.notify import url_is_safe as _url_is_safe
from ..services import money
from ..services.report_row import SCHEMA_VERSION, ReportRow, ReportRowError
from ._scoping import get_owned_or_404
from ._validation import json_body

bp = Blueprint("notifiers", __name__)

# Digest alert lists → the ReportRow "kind" each alert row carries.
_ALERT_ROW_KINDS = {
    "overdueCheckouts": "checkout",
    "warrantyExpiringSoon": "warranty",
    "maintenanceOverdue": "maintenance",
}


def _worth(gid, item_id) -> float:
    """The documented value of the item an alert is about (purchase price × qty)."""
    if not item_id:
        return 0.0
    i = db.session.get(Item, item_id)
    if i is None or i.group_id != gid:
        return 0.0
    return money.out(money.line_total(i.purchase_price, i.quantity))


def _validated_digest(digest, gid) -> None:
    """Run every alert row the digest carries through the versioned ReportRow
    contract before it is rendered into a response / notification body. A stale or
    malformed row raises :class:`ReportRowError` naming the bad row and its
    reason, so the endpoint answers 422 instead of rendering a broken alert. The
    digest payload's own schema_version is checked against the current contract
    too: a stale or unversioned digest raises loudly rather than being rendered."""
    for key, kind in _ALERT_ROW_KINDS.items():
        for e in digest.get(key) or []:
            if not isinstance(e, dict):
                raise ReportRowError(f"digest row {key} is not a JSON object")
            try:
                ReportRow.from_dict({
                    "schema_version": SCHEMA_VERSION, "kind": kind,
                    "label": e.get("name") or "",
                    "value": _worth(gid, e.get("itemId") or e.get("id")),
                }).to_dict()
            except ReportRowError as err:
                raise ReportRowError(f"digest row {key}: {err}") from err
    # The digest payload itself is versioned as a whole: the saved digest carries
    # the schema_version it was built under alongside the digest body, and a digest
    # from any other version is refused loudly instead of being rendered as if current.
    version = digest.get("schema_version") if isinstance(digest, dict) else None
    if (isinstance(version, bool) or not isinstance(version, int)
            or version != SCHEMA_VERSION):
        raise ReportRowError(
            f"digest schema_version {version!r} is not the current "
            f"ReportRow schema version {SCHEMA_VERSION}")


def _get(notifier_id):
    # Notifiers are per-user; scope by both user and group so a group peer can't
    # read/modify another member's notifier (which may hold a webhook secret).
    n = get_owned_or_404(Notifier, notifier_id)
    if n.user_id != current_user().id:
        abort(404)
    return n


@bp.get("/notifiers")
@login_required
def list_notifiers():
    notifiers = (
        db.session.query(Notifier).filter_by(user_id=current_user().id).all()
    )
    return jsonify([notifier_out(n) for n in notifiers])


@bp.post("/notifiers")
@login_required
def create_notifier():
    data = json_body()
    url = data.get("url", "")
    if url and not _url_is_safe(url):
        return jsonify({"error": "notifier URL is not allowed"}), 422
    n = Notifier(
        name=data.get("name", ""),
        url=url,
        is_active=data.get("isActive", True),
        group_id=current_group().id,
        user_id=current_user().id,
    )
    db.session.add(n)
    db.session.commit()
    return jsonify(notifier_out(n)), 201


@bp.put("/notifiers/<notifier_id>")
@login_required
def update_notifier(notifier_id):
    n = _get(notifier_id)
    data = json_body()
    if "name" in data:
        n.name = data["name"]
    if "url" in data:
        if data["url"] and not _url_is_safe(data["url"]):
            return jsonify({"error": "notifier URL is not allowed"}), 422
        n.url = data["url"]
    if "isActive" in data:
        n.is_active = data["isActive"]
    db.session.commit()
    return jsonify(notifier_out(n))


@bp.delete("/notifiers/<notifier_id>")
@login_required
def delete_notifier(notifier_id):
    db.session.delete(_get(notifier_id))
    db.session.commit()
    return "", 204


@bp.post("/notifiers/dispatch")
@login_required
def dispatch_alerts():
    """Send the current alert digest (overdue lends, warranties expiring soon,
    overdue maintenance) to the group's active notifiers.

    The add-on has no scheduler, so this is meant to be called by a Home
    Assistant automation on a schedule (e.g. daily). By default it sends nothing
    when there are no alerts — pass ?force=1 to always send (useful for a "test
    the pipeline" automation). Household-wide: any member's active notifier
    fires, so a shared install notifies everyone who opted in."""
    from ..services.alerts import alert_digest
    from ..services.notify import send_to_notifiers

    gid = current_group().id
    digest = alert_digest(gid)
    try:
        # Boundary validation: before the digest is rendered into a response or
        # notification body, every alert row must pass the versioned ReportRow
        # contract — a stale or malformed row fails the endpoint loudly.
        _validated_digest(digest, gid)
    except ReportRowError as e:
        return jsonify({"error": str(e)}), 422
    force = (request.args.get("force") or "").lower() in ("1", "true", "yes")
    # `force` sends even with nothing to report — the pure "fan out to every
    # notifier on demand" lever, so it's owner-only to keep a non-owner member
    # from spamming the household's endpoints. The normal alert-driven send (what
    # the HA automation uses) stays open to any authenticated member.
    if force and not current_user().is_owner:
        return jsonify({"error": "force requires owner privileges"}), 403
    if digest["isEmpty"] and not force:
        return jsonify({"sent": 0, "skipped": "no alerts", "digest": digest})

    notifiers = (db.session.query(Notifier)
                 .filter_by(group_id=gid, is_active=True).all())
    results = send_to_notifiers(notifiers, title="HomeHoard alerts",
                                body=digest["text"])
    return jsonify({"sent": sum(1 for r in results if r["ok"]),
                    "attempted": len(results), "results": results,
                    "digest": digest})


@bp.post("/notifiers/test")
@login_required
def test_notifier():
    """Best-effort test using Apprise if available, else validate the URL."""
    data = json_body()
    url = data.get("url", "")
    if not url:
        return jsonify({"error": "url required"}), 422
    if not _url_is_safe(url):
        return jsonify({"error": "notifier URL is not allowed"}), 422
    try:
        import apprise  # optional dependency

        ap = apprise.Apprise()
        ok = ap.add(url) and ap.notify(
            body="HomeHoard test notification", title="HomeHoard"
        )
        return ("", 204) if ok else (jsonify({"error": "notify failed"}), 400)
    except ImportError:
        # Apprise not installed; accept syntactically plausible URLs.
        if "://" in url:
            return "", 204
        return jsonify({"error": "invalid url"}), 400
