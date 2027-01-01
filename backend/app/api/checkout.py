"""Check items in and out — 'yes it's here' vs 'no, it's out'."""
from flask import Blueprint, request, jsonify, abort

from ..extensions import db
from ..models import Item, CheckoutEntry
from ..auth import login_required, current_group
from ._scoping import get_owned_or_404
from ._validation import abort_fields, json_body, list_limit, snooze_until
from ..schemas.serializers import checkout_flags, item_out, item_summary, checkout_out, iso
from ..services.report_dates import DUE_HELP, parse_due, today_local
from ..timeutil import to_local, utcnow
from ..services import vault
from ..services.history import log_event
from ..services.holdings import lock_item

bp = Blueprint("checkout", __name__)


def _due(data):
    """The body's due date, in the household's time zone. A date nobody can read is a
    422: it used to be stored as "no due date" behind a 200."""
    try:
        return parse_due(data.get("due"), today_local(current_group()))
    except ValueError:
        abort_fields({"due": DUE_HELP}, DUE_HELP)


def _get_item(item_id) -> Item:
    item = get_owned_or_404(Item, item_id)
    if not vault.readable(item):
        abort(404)  # hidden: indistinguishable from absent
    return item


@bp.post("/items/<item_id>/checkout")
@login_required
def check_out(item_id):
    item = _get_item(item_id)
    lock_item(item)  # two simultaneous checkouts: the second must see the first
    if item.checked_out:
        return jsonify({"error": "This item is already checked out.",
                        "checkedOutTo": item.checked_out_to}), 409
    data = request.get_json(silent=True) or {}
    item.checked_out = True
    item.checked_out_to = (data.get("person") or "").strip()
    item.checked_out_at = utcnow()
    item.checkout_due = _due(data)
    # A new lend is a new round: a checkout snooze left over from an earlier
    # lend must never mask this one going overdue. The low-stock snooze is
    # another list's and stays.
    item.checkout_snoozed_until = None
    db.session.add(
        CheckoutEntry(
            action="out", person=item.checked_out_to,
            notes=data.get("notes", ""), due=item.checkout_due, item_id=item.id,
        )
    )
    # The lend itself, in the same transaction: the item went out to this holder.
    # A checkout does not change the quantity — the item is still on hand, counted
    # as it is — so the log records the holder: nobody -> the person.
    log_event(db.session, item, "checkout", new=item.checked_out_to or None)
    db.session.commit()
    return jsonify(item_out(item))


@bp.patch("/items/<item_id>/checkout")
@login_required
def update_checkout(item_id):
    """Add or edit the details of an *active* checkout (who / due / notes).

    Powers the "check out now, add details next" flow: the item is already
    checked out, this fills in the optional bits afterwards.
    """
    item = _get_item(item_id)
    lock_item(item)
    if not item.checked_out:
        return jsonify({"error": "This item is not checked out."}), 409
    data = request.get_json(silent=True) or {}
    holder_before = item.checked_out_to or None

    if "person" in data:
        item.checked_out_to = (data.get("person") or "").strip()
    if "due" in data:
        due = _due(data)
        # A new due day is a new round: the snooze was for the old one, and must
        # never mask the item going overdue again. Same day = keep the snooze.
        if (due and due.date()) != (item.checkout_due and item.checkout_due.date()):
            item.checkout_snoozed_until = None
        item.checkout_due = due

    # Mirror the edits onto the open "out" entry so the history stays accurate.
    out_entry = next(
        (e for e in sorted(item.checkout_entries, key=lambda e: e.created_at, reverse=True)
         if e.action == "out"),
        None,
    )
    if out_entry is not None:
        if "person" in data:
            out_entry.person = item.checked_out_to
        if "due" in data:
            out_entry.due = item.checkout_due
        if "notes" in data:
            out_entry.notes = data.get("notes") or ""

    # The holder changing hands is the change worth a line — a due-date or notes
    # tweak is not one. Same transaction as the edit it describes.
    if (item.checked_out_to or None) != holder_before:
        log_event(db.session, item, "checkout",
                  old=holder_before, new=item.checked_out_to or None)
    db.session.commit()
    return jsonify(item_out(item))


@bp.post("/items/<item_id>/checkin")
@login_required
def check_in(item_id):
    item = _get_item(item_id)
    lock_item(item)
    if not item.checked_out:
        return jsonify({"error": "This item is not checked out."}), 409
    data = request.get_json(silent=True) or {}
    holder_before = item.checked_out_to or None
    db.session.add(
        CheckoutEntry(
            action="in", person=item.checked_out_to,
            notes=data.get("notes", ""), item_id=item.id,
        )
    )
    item.checked_out = False
    item.checked_out_to = ""
    item.checked_out_at = None
    item.checkout_due = None
    # Back home: the checkout snooze ends with the checkout, in the same commit
    # — a stale snooze must never mask the next round. Low stock keeps its own.
    item.checkout_snoozed_until = None
    # In the same transaction: whoever had it, now nobody.
    log_event(db.session, item, "checkin", old=holder_before)
    db.session.commit()
    return jsonify(item_out(item))


@bp.post("/items/<item_id>/checkin/undo")
@login_required
def undo_check_in(item_id):
    """Take back a check-in: the item is out again with the same person, date and
    due date, and the check-in leaves the history.

    ``entryId`` names the check-in to take back (checkoutHistory[0] in its
    answer). An Undo can be late: if anything happened to the item's checkout
    since then, it is refused, never applied to a later round."""
    item = _get_item(item_id)
    lock_item(item)
    entries = sorted(item.checkout_entries, key=lambda e: e.created_at, reverse=True)
    if (item.checked_out or len(entries) < 2 or entries[0].action != "in"
            or entries[0].id != json_body().get("entryId") or entries[1].action != "out"):
        return jsonify({"error": "You cannot undo this check in, because the item "
                                 "changed after it. Check the item out again."}), 409
    last_in, last_out = entries[0], entries[1]
    item.checked_out = True
    item.checked_out_to = last_out.person
    item.checked_out_at = last_out.created_at
    item.checkout_due = last_out.due
    item.checkout_entries.remove(last_in)
    db.session.delete(last_in)
    db.session.commit()
    return jsonify(item_out(item))


@bp.post("/items/<item_id>/checkout/snooze")
@login_required
def snooze_checkout(item_id):
    """Quiet this item's CHECKOUT attention (overdue and due soon) until a
    calendar day — the twin of POST /items/<id>/snooze, same {"until":
    "YYYY-MM-DD"} body and rules, on the checkout's own column so it never
    quiets the item's low stock. /checkouts keeps the row, carrying
    snoozedUntil. Checking it in, or lending it out again, ends the snooze."""
    item = _get_item(item_id)  # group-scoped + vault-guarded: hidden reads as absent
    item.checkout_snoozed_until = snooze_until(json_body(), current_group())
    db.session.commit()
    return jsonify(item_out(item))


@bp.delete("/items/<item_id>/checkout/snooze")
@login_required
def unsnooze_checkout(item_id):
    """Clear the checkout snooze. Idempotent, like the item twin."""
    item = _get_item(item_id)
    item.checkout_snoozed_until = None
    db.session.commit()
    return jsonify(item_out(item))


@bp.get("/items/<item_id>/checkout")
@login_required
def history(item_id):
    item = _get_item(item_id)
    entries = sorted(item.checkout_entries, key=lambda e: e.created_at, reverse=True)
    return jsonify(
        {
            "checkedOut": item.checked_out,
            "checkedOutTo": item.checked_out_to,
            "history": [checkout_out(e) for e in entries],
        }
    )


@bp.get("/checkouts")
@login_required
def all_checked_out():
    """Every item currently checked out — 'who has what'.

    ``?limit=`` caps ``items`` (1..1000; omitted = all, non-integer ignored);
    ``total`` is the length of ``items`` as before."""
    items = (
        vault.visible(db.session.query(Item))
        .filter_by(group_id=current_group().id, checked_out=True)
        .order_by(Item.checked_out_at.asc())
        .limit(list_limit())
        .all()
    )
    today = to_local(utcnow()).date()
    out = []
    for i in items:
        data = item_summary(i)
        data["checkedOutTo"] = i.checked_out_to
        data["checkedOutAt"] = iso(i.checked_out_at)
        data["checkoutDue"] = iso(i.checkout_due)
        data |= checkout_flags(i.checkout_due, today)
        # The app's list keeps a snoozed checkout (the UI dims it); only the
        # digest and the HA summary go quiet on it. The checkout's own snooze.
        data["snoozedUntil"] = iso(i.checkout_snoozed_until)
        out.append(data)
    return jsonify({"items": out, "total": len(out)})
