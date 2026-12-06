"""Acknowledge / snooze the household's attention rows — one per alert family.

An attention row (overdue checkout, low stock, warranty expiring soon, overdue
maintenance) can be dealt with straight from the UI: a one-tap Acknowledge closes
it, a Snooze defers it. Both persist an ``AttentionAck`` — the same row the DB task
added, keyed on (group, kind, item) — so the digest, the HA summary and the SPA
all read one source of truth and the row stops nagging (or reappears).

The UNIQUE constraint makes a re-ack an upsert: the SAME row gets a fresh
acked_at / reason / until_date, never a second ack stacking up.

Undoing is clearing the ack again: POST /attention/undo drops the ack row, which
restores the attention row to active and takes the action out of the recent-actions
log. The household can simply ack / snooze the same (kind, item) afterwards.
"""
from datetime import timedelta

from flask import Blueprint, jsonify, abort

from ..extensions import db
from ..models import AttentionAck, Item
from ..auth import login_required, current_group
from ..schemas.serializers import attention_ack_out, attention_hidden_out
from ..services import vault
from ..services.alerts import ATTENTION_KINDS, live_hidden_acks, recent_ack_actions
from ..timeutil import to_local, utcnow
from ._scoping import get_owned_or_404
from ._validation import json_body

bp = Blueprint("attention", __name__)


def _get_item(item_id) -> Item:
    """The item an ack addresses: this group + vault-visible (else 404)."""
    item = get_owned_or_404(Item, item_id)
    if not vault.readable(item):
        abort(404)  # hidden: indistinguishable from absent
    return item


def _find_ack(group_id: str, kind: str, item_id: str):
    return (
        db.session.query(AttentionAck)
        .filter_by(group_id=group_id, kind=kind, item_id=item_id)
        .first()
    )


def _store_ack(group_id: str, kind: str, item_id: str, *, reason, until_date):
    """Upsert the (group, kind, item) ack row; returns ``(ack, created)``."""
    ack = _find_ack(group_id, kind, item_id)
    created = ack is None
    if created:
        ack = AttentionAck(
            group_id=group_id, kind=kind, item_id=item_id,
            reason=reason, acked_at=utcnow(), until_date=until_date,
        )
        db.session.add(ack)
    else:
        ack.reason = reason
        ack.acked_at = utcnow()
        ack.until_date = until_date
    db.session.commit()
    return ack, created


def _ack_fields(data: dict):
    """Validate an ack/snooze body -> ``((kind, item_id, reason), None)`` or
    ``(None, (error_response, 422))``."""
    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in ATTENTION_KINDS:
        return None, (jsonify({"error": f"kind must be one of: {', '.join(ATTENTION_KINDS)}"}), 422)
    item_id = data.get("itemId")
    item_id = item_id.strip() if isinstance(item_id, str) else ""
    if not item_id:
        return None, (jsonify({"error": "itemId is required"}), 422)
    reason = data.get("reason")
    if reason is not None and not isinstance(reason, str):
        return None, (jsonify({"error": "reason must be a string"}), 422)
    return (kind, item_id, reason), None


@bp.post("/attention/ack")
@login_required
def ack():
    """One-tap acknowledge: close the alert (until_date cleared)."""
    data = json_body()
    target, err = _ack_fields(data)
    if err:
        return err
    kind, item_id, reason = target
    item = _get_item(item_id)  # 404: absent / foreign group / hidden
    ack, created = _store_ack(
        current_group().id, kind, item.id, reason=reason, until_date=None,
    )
    return jsonify(attention_ack_out(ack)), (201 if created else 200)


@bp.post("/attention/snooze")
@login_required
def snooze():
    """Snooze the alert: until_date = today + days, so it stops nagging till then."""
    data = json_body()
    target, err = _ack_fields(data)
    if err:
        return err
    kind, item_id, reason = target
    days = data.get("days")
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        return jsonify({"error": "days must be a positive integer"}), 422
    item = _get_item(item_id)  # 404: absent / foreign group / hidden
    until_date = to_local(utcnow()).date() + timedelta(days=days)
    ack, created = _store_ack(
        current_group().id, kind, item.id, reason=reason, until_date=until_date,
    )
    return jsonify(attention_ack_out(ack)), (201 if created else 200)


def _clear_ack(group_id: str, kind: str, item_id: str) -> bool:
    """Drop the (group, kind, item) ack — the reversal of an acknowledge / snooze.
    Returns True when a row was cleared, False when there was none to clear."""
    ack = _find_ack(group_id, kind, item_id)
    if ack is None:
        return False
    db.session.delete(ack)
    db.session.commit()
    return True


@bp.delete("/attention/ack/<kind>/<item_id>")
@login_required
def clear_ack(kind: str, item_id: str):
    """Clear the ack — the row reappears (unsnooze / full un-ack).

    The item lookup carries the group + vault scoping (404, never 403); an
    unknown kind simply has no ack row, so clearing is idempotent.
    """
    item = _get_item(item_id)
    _clear_ack(current_group().id, kind, item.id)
    return "", 204


@bp.post("/attention/undo")
@login_required
def undo():
    """Undo a previous acknowledge / snooze — the reversal behind the
    "Recently handled" feed's Undo button (POST /attention/undo).

    Undoing IS clearing the ack: a pure ack hides its alert until cleared, a
    snooze hides it until its ``until_date``, and clearing the row drops the
    hide — restoring the alert to active and taking it out of the recent-actions
    log, which is read off the ack rows themselves. Idempotent: undoing an
    already-undone action is a no-op, and the household can simply ack / snooze
    the same (kind, item) again afterwards — the upsert turns a fresh ack into a
    new row, so a redo after an undo is an ordinary new action.
    """
    data = json_body()
    target, err = _ack_fields(data)
    if err:
        return err
    kind, item_id, _reason = target
    item = _get_item(item_id)  # 404: absent / foreign group / hidden
    _clear_ack(current_group().id, kind, item.id)
    return "", 204


@bp.get("/attention/hidden")
@login_required
def hidden():
    """The group's live attention acks — the rows the household set aside — with the
    reason and snooze-until they carry, so the SPA can offer a "Show N acknowledged"
    reveal and let the user un-ack straight from the dashboard.

    Same live-ack rule as the summary / digest (a pure ack hides until it is cleared
    by hand; a snooze hides until its ``until_date``), so the list the user is offered
    is exactly the set the filtered lists stepped aside for. Expired snoozes are not
    live and therefore not listed.
    """
    rows = []
    for ack in live_hidden_acks(current_group().id, today=to_local(utcnow()).date()):
        item = db.session.get(Item, ack.item_id)
        if item is None or not vault.readable(item):
            continue  # absent / vault-hidden: indistinguishable from absent
        rows.append(attention_hidden_out(ack, item))
    return jsonify({"items": rows})


@bp.get("/attention/recent")
@login_required
def recent():
    """The household's last acknowledgement / snooze actions, newest first.

    The same shape the digest carries as ``recentActions``: an action that was undone
    (its ack cleared) is not listed, because the log is read off the ack rows themselves
    rather than from a separate log table.
    """
    return jsonify({"items": recent_ack_actions(current_group().id)})
