from flask import Blueprint, request, jsonify, abort

from ..extensions import db
from ..models import Notifier
from ..auth import login_required, current_group, current_user
from ..schemas.serializers import notifier_out
from ..timeutil import utcnow
# The SSRF guard lives in the service so the API and the dispatcher share one
# definition and both validate at the point of use. _apprise_send is the
# service's single-send primitive (bounded by SEND_TIMEOUT_SECONDS, sanitized
# error reasons, never raises) — reused by the test endpoint so a manual test
# exercises the exact delivery path dispatch uses, instead of a second inline
# Apprise call that would drift from it.
from ..services.notify import _apprise_send, url_is_safe as _url_is_safe
from ._scoping import get_owned_or_404
from ._validation import json_body

bp = Blueprint("notifiers", __name__)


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
        return jsonify({"error": "This notifier URL is not allowed. Enter a different URL."}), 422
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
            return jsonify({"error": "This notifier URL is not allowed. Enter a different URL."}), 422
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


def _record_delivery_results(notifiers, results):
    """Persist each targeted notifier's most recent delivery outcome on its
    row, then commit once for the whole batch. Read-modify-write of
    consecutive_failures is last-write-wins by design: dispatch is driven by a
    single daily automation, so there is no concurrent writer to arbitrate."""
    by_id = {n.id: n for n in notifiers}
    now = utcnow()
    for r in results:
        n = by_id.get(r["id"])
        if n is None:  # row vanished mid-send; nothing to update
            continue
        n.last_sent_at = now
        n.last_ok = r["ok"]
        n.last_error = r["error"]  # already sanitized ('blocked' on SSRF refusal)
        n.consecutive_failures = (
            0 if r["ok"] else (n.consecutive_failures or 0) + 1)
    db.session.commit()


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
    force = (request.args.get("force") or "").lower() in ("1", "true", "yes")
    # `force` sends even with nothing to report — the pure "fan out to every
    # notifier on demand" lever, so it's owner-only to keep a non-owner member
    # from spamming the household's endpoints. The normal alert-driven send (what
    # the HA automation uses) stays open to any authenticated member.
    if force and not current_user().is_owner:
        return jsonify({"error": "Only an owner can use force."}), 403
    if digest["isEmpty"] and not force:
        return jsonify({"sent": 0, "skipped": "no alerts", "digest": digest})

    notifiers = (db.session.query(Notifier)
                 .filter_by(group_id=gid, is_active=True).all())
    results = send_to_notifiers(notifiers, title="HomeHoard alerts",
                                body=digest["text"])
    _record_delivery_results(notifiers, results)
    return jsonify({"sent": sum(1 for r in results if r["ok"]),
                    "attempted": len(results), "results": results,
                    "digest": digest})


@bp.post("/notifiers/test")
@login_required
def test_notifier():
    """Test one URL and report honestly what was verified.

    200 + ``{'delivered', 'validated'}`` (plus a sanitized ``error`` reason
    when a delivery was attempted and failed): 'validated' means the URL
    passed the scheme/SSRF guard; 'delivered' is True only when a send
    actually succeeded. Without Apprise the send cannot be attempted, so
    'delivered' is False — a bare 204 used to read as success for a URL
    nothing had ever been verified against. Delivery goes through the
    service's bounded, sanitized sender: a dead or hung notifier yields a
    prompt 200 with delivered=False, never an exception or a stuck request."""
    data = json_body()
    url = data.get("url", "")
    if not url:
        return jsonify({"error": "Enter a notifier URL."}), 422
    if not _url_is_safe(url):
        return jsonify({"error": "notifier URL is not allowed"}), 422
    if "://" not in url:
        # Not a notifier-URL shape at all; nothing downstream could use it.
        return jsonify({"error": "invalid url"}), 400
    try:
        import apprise  # noqa: F401 — optional dependency; presence check only
    except ImportError:
        # The URL passed scheme/SSRF validation, but delivery cannot be
        # verified without Apprise. Say exactly that — no false success.
        return jsonify({"delivered": False, "validated": True})
    ok, error = _apprise_send(url, "HomeHoard",
                              "HomeHoard test notification")
    result = {"delivered": ok, "validated": True}
    if error:
        # Sanitized by the sender: exception type + URL scheme only, never
        # the URL (its authority is the provider token) or str(exc).
        result["error"] = error
    return jsonify(result)
