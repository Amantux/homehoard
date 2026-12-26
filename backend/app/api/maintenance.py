import calendar
from datetime import datetime

from flask import Blueprint, request, jsonify, abort

from ..extensions import db
from ..models import Item, MaintenanceEntry
from ..auth import login_required, current_group
from ._scoping import get_owned_or_404
from ._validation import json_body, snooze_until
from ..schemas.serializers import maintenance_out
from ..services.report_dates import is_past_due
from ..timeutil import to_local, utcnow
from ..services import money
from ..services import vault
from ..services.holdings import lock_item

bp = Blueprint("maintenance", __name__)


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_recur(value):
    """recurMonths from the wire: positive int, else None (one-shot)."""
    try:
        months = int(value)
    except (TypeError, ValueError):
        return None
    return months if months > 0 else None


def _add_months(dt: datetime, months: int) -> datetime:
    """Calendar-aware month add: Jan 31 + 1 month clamps to Feb 28/29."""
    month0 = dt.month - 1 + months
    year = dt.year + month0 // 12
    month = month0 % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def _spawn_next(entry: MaintenanceEntry) -> MaintenanceEntry:
    """Roll a completed recurring entry forward: next occurrence scheduled at
    completed_date + recur_months; the completed entry stays as history."""
    nxt = MaintenanceEntry(
        name=entry.name,
        description=entry.description,
        recur_months=entry.recur_months,
        scheduled_date=_add_months(entry.completed_date, entry.recur_months),
        item_id=entry.item_id,
    )
    db.session.add(nxt)
    return nxt


def _refuse_negative_cost(value) -> None:
    """422 on a negative cost, the same rule items apply to prices (items._validate_money)."""
    if money.is_negative(value):
        abort(422, description="cost must not be negative")


def _get_item(item_id) -> Item:
    item = get_owned_or_404(Item, item_id)
    if not vault.readable(item):
        abort(404)  # hidden: indistinguishable from absent
    return item


@bp.get("/maintenance")
@login_required
def all_maintenance():
    """Aggregate maintenance across the whole group (for the Maintenance page)."""
    entries = (
        vault.visible(db.session.query(MaintenanceEntry)
                      .join(Item, Item.id == MaintenanceEntry.item_id))
        .filter(Item.group_id == current_group().id)
        .all()
    )
    status = request.args.get("status")  # scheduled | completed | both
    # Scheduled dates are calendar dates: overdue from the household's local day
    # after, the rule the digest and the HA summary use (report_dates.is_past_due).
    today = to_local(utcnow()).date()
    out = []
    for e in entries:
        is_completed = e.completed_date is not None
        if status == "scheduled" and is_completed:
            continue
        if status == "completed" and not is_completed:
            continue
        data = maintenance_out(e)
        data["itemName"] = e.item.name if e.item else None
        data["hidden"] = bool(e.item.hidden)
        # "Done" is refused on these (update_entry), so the page does not offer it.
        data["itemArchived"] = bool(e.item.archived)
        data["itemSold"] = e.item.sold_date is not None
        data["status"] = "completed" if is_completed else "scheduled"
        data["overdue"] = not is_completed and is_past_due(e.scheduled_date, today)
        out.append(data)
    out.sort(
        key=lambda d: d.get("completedDate") or d.get("scheduledDate") or "",
        reverse=True,
    )
    return jsonify(
        {
            "entries": out,
            "costTotal": money.out(sum(
                (e.cost or money.ZERO) for e in entries if e.completed_date),
            ),
        }
    )


@bp.get("/items/<item_id>/maintenance")
@login_required
def list_entries(item_id):
    item = _get_item(item_id)
    entries = sorted(
        item.maintenance_entries,
        key=lambda e: e.completed_date or e.scheduled_date or e.created_at,
        reverse=True,
    )
    completed = [e for e in entries if e.completed_date]
    cost = sum((e.cost or money.ZERO) for e in completed) or money.ZERO
    avg = (cost / len(completed)) if completed else money.ZERO
    return jsonify(
        {
            "entries": [maintenance_out(e) for e in entries],
            "costTotal": money.out(cost),
            "costAverage": money.out(avg),
        }
    )


@bp.post("/items/<item_id>/maintenance")
@login_required
def create_entry(item_id):
    item = _get_item(item_id)
    data = json_body()
    _refuse_negative_cost(data.get("cost"))
    entry = MaintenanceEntry(
        name=data.get("name", ""),
        description=data.get("description", ""),
        cost=money.to_money(data.get("cost")),
        scheduled_date=_parse_dt(data.get("scheduledDate")),
        completed_date=_parse_dt(data.get("completedDate")),
        recur_months=_parse_recur(data.get("recurMonths")),
        item_id=item.id,
    )
    db.session.add(entry)
    # Logged as already done in one step ("did it today, repeat every 6
    # months") — roll forward immediately.
    if entry.recur_months and entry.completed_date:
        _spawn_next(entry)
    db.session.commit()
    return jsonify(maintenance_out(entry)), 201


@bp.put("/items/<item_id>/maintenance/<entry_id>")
@login_required
def update_entry(item_id, entry_id):
    # Two "Done" taps at the same time: the second must see the first, or both
    # would add the next job.
    lock_item(_get_item(item_id))
    entry = db.session.get(MaintenanceEntry, entry_id)
    if (not entry or entry.item_id != item_id
            or entry.item.group_id != current_group().id):  # no group_id column; scope via item
        abort(404)
    data = json_body()
    # A one-tap "Done" can be days old, or already tapped on another phone. It asks
    # to be refused once there is nothing left to do, because writing again would
    # rewrite when the job was done. The app's edit form doesn't ask: correcting a
    # date is a real edit there.
    if data.get("onlyIfOpen") and (entry.completed_date is not None
                                   or entry.item.archived or entry.item.sold_date):
        abort(409, description="This maintenance job is no longer open. It was already "
                               "completed, or its item was sold or archived.")
    if "name" in data:
        entry.name = data["name"]
    if "description" in data:
        entry.description = data["description"]
    if "cost" in data:
        _refuse_negative_cost(data["cost"])
        entry.cost = money.to_money(data["cost"])
    if "scheduledDate" in data:
        scheduled = _parse_dt(data["scheduledDate"])
        # A new date is a new round: the snooze was for the old one being
        # late, and must never mask the job going overdue again. Compared by
        # calendar day, so re-saving the same date keeps the snooze.
        def day(v):
            return v.date() if v else None
        if day(scheduled) != day(entry.scheduled_date):
            entry.snoozed_until = None
        entry.scheduled_date = scheduled
    if "recurMonths" in data:
        entry.recur_months = _parse_recur(data["recurMonths"])
    was_completed = entry.completed_date is not None
    if "completedDate" in data:
        entry.completed_date = _parse_dt(data["completedDate"])
    # Completing the job ends its snooze, in the same commit (the HA onlyIfOpen
    # Done button is such a write too). Re-saving a completed entry does not.
    if entry.completed_date and not was_completed:
        entry.snoozed_until = None
    # Spawn only on the not-completed -> completed transition, so re-saving an
    # already-completed entry can never duplicate the next occurrence.
    nxt = None
    if entry.recur_months and entry.completed_date and not was_completed:
        nxt = _spawn_next(entry)
    db.session.commit()
    # nextId: the job this write added, so an Undo can take that one away again.
    return jsonify({**maintenance_out(entry), "nextId": nxt.id if nxt else None})


def _get_entry(item_id, entry_id) -> MaintenanceEntry:
    """The entry under <item_id>, or 404. The entry has no group_id column, so
    it scopes via its (vault-guarded) item: a foreign, hidden, unknown or
    mismatched id is one indistinguishable 404."""
    _get_item(item_id)
    entry = db.session.get(MaintenanceEntry, entry_id)
    if (not entry or entry.item_id != item_id
            or entry.item.group_id != current_group().id):
        abort(404)
    return entry


@bp.post("/items/<item_id>/maintenance/<entry_id>/reopen")
@login_required
def reopen_entry(item_id, entry_id):
    """Undo "Mark done": the job is open again, and the next job that completing it
    added (``nextId`` in that answer) goes away in the same commit.

    Refused when that next job is no longer as it was added (changed, done, or has
    a video): deleting it would lose work. A caller that does not send ``nextId``
    gets the same: the unchanged next job is looked up, never left as a second
    open copy."""
    lock_item(_get_item(item_id))
    entry = _get_entry(item_id, entry_id)
    if entry.completed_date is None:
        return jsonify({"error": "This maintenance job is already open."}), 409

    def untouched(job):
        return (job.id != entry.id and entry.recur_months and job.completed_date is None
                and not job.attachments and job.name == entry.name and job.scheduled_date
                and job.scheduled_date.date()
                == _add_months(entry.completed_date, entry.recur_months).date())

    next_id = json_body().get("nextId")
    if isinstance(next_id, str):
        # A next job someone deleted in the meantime needs nothing more.
        nxt = db.session.get(MaintenanceEntry, next_id)
        if nxt is not None and nxt.item_id != item_id:
            nxt = None
        refused = nxt is not None and not untouched(nxt)
    else:
        nxt = next((j for j in entry.item.maintenance_entries if untouched(j)), None)
        refused = bool(entry.recur_months) and nxt is None
    if refused:
        return jsonify({"error": "You cannot undo this, because the next job changed. "
                                 "Open the item to correct the jobs."}), 409
    if nxt is not None:
        db.session.delete(nxt)
    entry.completed_date = None
    db.session.commit()
    return jsonify(maintenance_out(entry))


@bp.post("/items/<item_id>/maintenance/<entry_id>/snooze")
@login_required
def snooze_entry(item_id, entry_id):
    """Quiet this job's overdue attention until a calendar day — the twin of
    POST /items/<id>/snooze, same {"until": "YYYY-MM-DD"} body and rules. The
    maintenance list keeps the job, carrying snoozedUntil; completing it ends
    the snooze."""
    entry = _get_entry(item_id, entry_id)
    entry.snoozed_until = snooze_until(json_body(), current_group())
    db.session.commit()
    return jsonify(maintenance_out(entry))


@bp.delete("/items/<item_id>/maintenance/<entry_id>/snooze")
@login_required
def unsnooze_entry(item_id, entry_id):
    """Clear the snooze. Idempotent, like the item twin."""
    entry = _get_entry(item_id, entry_id)
    entry.snoozed_until = None
    db.session.commit()
    return jsonify(maintenance_out(entry))


@bp.delete("/items/<item_id>/maintenance/<entry_id>")
@login_required
def delete_entry(item_id, entry_id):
    _get_item(item_id)
    entry = db.session.get(MaintenanceEntry, entry_id)
    if (not entry or entry.item_id != item_id
            or entry.item.group_id != current_group().id):  # no group_id column; scope via item
        abort(404)
    db.session.delete(entry)
    db.session.commit()
    return "", 204
