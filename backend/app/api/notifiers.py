from urllib.parse import urlparse

from flask import Blueprint, request, jsonify, abort

from ..extensions import db
from ..models import Notifier
from ..auth import login_required, current_group, current_user
from ..schemas.serializers import notifier_out
# The SSRF guard lives in the service so the API and the dispatcher share one
# definition and both validate at the point of use.
from ..services.notify import url_is_safe as _url_is_safe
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
    from ..services.notify import ping_heartbeat, send_to_notifiers

    gid = current_group().id
    digest = alert_digest(gid)
    force = (request.args.get("force") or "").lower() in ("1", "true", "yes")
    # `force` sends even with nothing to report — the pure "fan out to every
    # notifier on demand" lever, so it's owner-only to keep a non-owner member
    # from spamming the household's endpoints. The normal alert-driven send (what
    # the HA automation uses) stays open to any authenticated member.
    #
    # The dead-man's-switch heartbeat fires on ALL THREE exits of this endpoint,
    # exactly once per call (the exits are mutually exclusive): the monitor must
    # see "dispatcher alive" even when this call sent nothing — a quiet-day skip
    # or a refused force is still a live dispatcher. ping_heartbeat never raises
    # and is fully inert when no heartbeat_url is set, so no response or status
    # code changes on any path.
    if force and not current_user().is_owner:
        ping_heartbeat(current_group())
        return jsonify({"error": "Only an owner can use force."}), 403
    if digest["isEmpty"] and not force:
        ping_heartbeat(current_group())
        return jsonify({"sent": 0, "skipped": "no alerts", "digest": digest})

    notifiers = (db.session.query(Notifier)
                 .filter_by(group_id=gid, is_active=True).all())
    results = send_to_notifiers(notifiers, title="HomeHoard alerts",
                                body=digest["text"])
    ping_heartbeat(current_group())
    return jsonify({"sent": sum(1 for r in results if r["ok"]),
                    "attempted": len(results), "results": results,
                    "digest": digest})


_HEARTBEAT_URL_MAX = 2048  # mirrors Group.heartbeat_url's String(2048)


def _heartbeat_view(group):
    """The redacted view of a group's heartbeat config. Like a notifier URL,
    the heartbeat URL carries the monitor's token, so the FULL URL never leaves
    the backend: unset answers {'url': None}, set answers {'url': '<scheme>://'}
    — scheme only, never host, path, or query."""
    url = (getattr(group, "heartbeat_url", None) or "").strip()
    if not url:
        return {"url": None}
    return {"url": urlparse(url).scheme + "://"}


def _owner_only_403():
    # Mirrors dispatch_alerts' force lever: the heartbeat URL configures where
    # the household's monitor lives, so only an owner may read or change it.
    if not current_user().is_owner:
        return jsonify({"error": "heartbeat config requires owner privileges"}), 403
    return None


@bp.get("/notifiers/heartbeat")
@login_required
def get_heartbeat():
    """Owner-only: the group's heartbeat config, redacted to the URL scheme."""
    denied = _owner_only_403()
    if denied:
        return denied
    return jsonify(_heartbeat_view(current_group()))


@bp.put("/notifiers/heartbeat")
@login_required
def set_heartbeat():
    """Owner-only: store (or clear) the group's heartbeat URL.

    Missing/empty/None url clears the column to NULL — the complete rollback:
    the dead-man's-switch goes inert at once. A non-empty url must be a string
    of at most 2048 chars with an http/https scheme and pass the shared SSRF
    guard; anything else is refused with 422 and the stored value is untouched.
    The response only ever carries the redacted view."""
    denied = _owner_only_403()
    if denied:
        return denied
    data = json_body()
    url = data.get("url")
    group = current_group()
    if not url:
        group.heartbeat_url = None
        db.session.commit()
        return jsonify(_heartbeat_view(group))
    if not isinstance(url, str) or len(url) > _HEARTBEAT_URL_MAX:
        return jsonify({"error": "heartbeat URL is not allowed"}), 422
    try:
        scheme = urlparse(url).scheme.lower()
    except ValueError:  # malformed URL (e.g. bad IPv6 literal) — refuse
        scheme = ""
    if scheme not in ("http", "https") or not _url_is_safe(url):
        return jsonify({"error": "heartbeat URL is not allowed"}), 422
    group.heartbeat_url = url
    db.session.commit()
    return jsonify(_heartbeat_view(group))


@bp.post("/notifiers/heartbeat")
@login_required
def report_heartbeat():
    """The HA component's digest-sent report: fire the group's heartbeat ping
    once and answer with the redacted view. Standard route auth, like dispatch's
    normal send — any authenticated member may report (the companion uses the
    integration token); the ping itself is bounded and never raises, so this
    always returns 200."""
    from ..services.notify import ping_heartbeat

    group = current_group()
    ping_heartbeat(group)
    return jsonify(_heartbeat_view(group))


@bp.post("/notifiers/test")
@login_required
def test_notifier():
    """Send a test notification through Apprise; 501 when Apprise is not installed."""
    data = json_body()
    url = data.get("url", "")
    if not url:
        return jsonify({"error": "Enter a notifier URL."}), 422
    if not _url_is_safe(url):
        return jsonify({"error": "This notifier URL is not allowed. Enter a different URL."}), 422
    try:
        import apprise  # optional dependency

        ap = apprise.Apprise()
        ok = ap.add(url) and ap.notify(
            body="HomeHoard test notification", title="HomeHoard"
        )
        return ("", 204) if ok else (jsonify({"error": "HomeHoard could not send the test notification. Check the notifier URL."}), 400)
    except ImportError:
        # Nothing here can send a notification, so a "test passed" would be a lie.
        return jsonify({"error": "No notification sender is installed on this "
                                 "server, so HomeHoard cannot test or use this "
                                 "notifier."}), 501
