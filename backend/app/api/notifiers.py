import hashlib
import json
from datetime import timedelta

from flask import Blueprint, request, jsonify, abort

from ..extensions import db
from ..models import DispatchState, Notifier
from ..auth import login_required, current_group, current_user
from ..schemas.serializers import notifier_out
from ..timeutil import as_utc, utcnow
# The SSRF guard lives in the service so the API and the dispatcher share one
# definition and both validate at the point of use.
from ..services.notify import url_is_safe as _url_is_safe
from ._scoping import get_owned_or_404
from ._validation import json_body

bp = Blueprint("notifiers", __name__)

# An unchanged digest re-notifies at most weekly: after this many days since
# the last full send, one condensed "Still open" reminder goes out instead of
# silence or a daily repeat. Fixed policy, not a config knob.
NUDGE_AFTER_DAYS = 7


def _attention_fingerprint(digest) -> str:
    """sha256 over the digest's rendered attention content (idea 215).

    One ``kind:json(row)`` string per row plus one ``counts:json`` line, sorted
    before hashing: covers every field the digest renders (a rename,
    reschedule or to-person change alters the body and must retrigger), is
    order-independent, and stores only a hash — no household data rests in
    the state table. The counts are hashed too: the due-soon array is capped
    at 10 rows while its count is not, so a count-only change (an 11th item
    entering the window) must still retrigger."""
    parts = []
    for kind, key in (("checkout", "overdueCheckouts"),
                      ("due-soon", "checkoutDueSoon"),
                      ("restock", "lowStock"),
                      ("warranty", "warrantyExpiringSoon"),
                      ("maintenance", "maintenanceOverdue")):
        for row in digest.get(key) or []:
            parts.append(f"{kind}:{json.dumps(row, sort_keys=True)}")
    parts.append("counts:" + json.dumps(digest.get("counts") or {},
                                        sort_keys=True))
    return hashlib.sha256("\n".join(sorted(parts)).encode()).hexdigest()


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
    fires, so a shared install notifies everyone who opted in.

    Change-aware (idea 215): a daily digest that hasn't changed since the last
    SUCCESSFUL send is skipped, with one condensed "Still open" nudge per week
    until something changes. Per-group state lives in dispatch_state; it is
    written only when at least one notifier accepted the send, so a delivery
    failure never silences the next retry."""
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
        return jsonify({"error": "force requires owner privileges"}), 403
    if digest["isEmpty"] and not force:
        return jsonify({"sent": 0, "skipped": "no alerts", "digest": digest})

    now = utcnow()
    fp = _attention_fingerprint(digest)
    state = db.session.get(DispatchState, gid)

    nudge = False
    if not force and state is not None and state.fingerprint == fp:
        # Unchanged digest: skip inside the week of the last full send …
        if now - as_utc(state.last_sent_at) < timedelta(days=NUDGE_AFTER_DAYS):
            return jsonify({"sent": 0, "skipped": "unchanged", "digest": digest})
        # … and at most one nudge per week after that.
        if (state.last_nudge_at is not None
                and now - as_utc(state.last_nudge_at) < timedelta(days=NUDGE_AFTER_DAYS)):
            return jsonify({"sent": 0, "skipped": "unchanged", "digest": digest})
        nudge = True

    if nudge:
        counts = digest["counts"]
        body = (f"Still open ({sum(counts.values())}): "
                f"{counts['restock']} low, "
                f"{counts['overdueCheckouts']} overdue for return, "
                f"{counts['checkoutDueSoon']} due soon, "
                f"{counts['warrantyExpiringSoon']} warranty expiring, "
                f"{counts['maintenanceOverdue']} maintenance overdue")
    else:
        body = digest["text"]

    notifiers = (db.session.query(Notifier)
                 .filter_by(group_id=gid, is_active=True).all())
    results = send_to_notifiers(notifiers, title="HomeHoard alerts", body=body)

    if any(r["ok"] for r in results):
        # Record state only on a delivered send (zero notifiers → no state, so
        # a notifier added later still gets the next full send).
        if state is None:
            state = DispatchState(group_id=gid, fingerprint=fp)
            db.session.add(state)
        if nudge:
            state.last_nudge_at = now
        else:
            state.fingerprint = fp
            state.last_sent_at = now
        db.session.commit()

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
