"""Stocktake sessions: count what is physically in one location or bin, then
write the counts back through the item write path.

The API layer stays thin (parse, scope, render); the invariants live here:

- ONE OPEN SESSION PER GROUP — backed by the partial unique index
  (uq_stocktake_open_per_group) so a concurrent double-start cannot slip two
  sessions in; start() checks first so the loser of the race gets a clean 409
  instead of an IntegrityError.
- The EXPECTED SET is the group's items placed in the scope RIGHT NOW —
  holdings are the source of truth (services/holdings.py), so a stocktake
  never goes stale against later moves. Vault-aware: vault.visible() keeps
  hidden items out while the vault is locked, so they can never leak into the
  expected or found lists. Archived items are excluded like every other item
  list.
- APPLY writes a count only for a `found` entry with a NON-NULL counted
  quantity, through items.py's _validate_quantity + _sync_holdings_from_item_
  form — the item-form write path — so a single-placement item takes the
  count and a multi-placement item keeps its per-holding quantities (that path
  ignores a form quantity by design). A NULL count or a `missing` outcome
  never writes anything — in particular never zeroes the item.
"""
import csv
import io
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import Conflict

from ..extensions import db
from ..models import Item, ItemHolding, StocktakeEntry, StocktakeSession
from ..schemas.serializers import iso, num
from ..timeutil import utcnow
from . import vault
from .csv_io import _csv_safe

OUTCOMES = ("found", "missing")


class StocktakeConflict(Conflict):
    """A stocktake state rejection — one-open-session, or a change against a
    session that is no longer open. Werkzeug's 409 IS the mapping: the central
    error handler renders it as {"error": <description>} like every other
    rejection (the FieldValidationError pattern — an exception that carries its
    own HTTP mapping), raised here in the service layer where the invariant
    lives, so the API never needs a try/except."""


def open_session(gid):
    """The group's open session, if any."""
    return (db.session.query(StocktakeSession)
            .filter_by(group_id=gid, status="open").first())


def require_open(session) -> None:
    """Every mutating route's gate: an applied/cancelled session is terminal."""
    if session.status != "open":
        raise StocktakeConflict(
            description=f"this stocktake is {session.status} — "
                        "it can no longer be changed")


def start(gid, location_id=None, bin_id=None) -> StocktakeSession:
    """Begin a session scoped to exactly one location or bin. The caller has
    already resolved both ids inside this group (the API's _scope), so the XOR
    is settled; what remains is the one-open-session rule."""
    if open_session(gid) is not None:
        raise StocktakeConflict(
            description="a stocktake is already open — apply or cancel it first")
    session = StocktakeSession(group_id=gid, status="open", started_at=utcnow(),
                               scope_location_id=location_id, scope_bin_id=bin_id)
    db.session.add(session)
    try:
        db.session.commit()
    except IntegrityError:
        # Lost the race against a concurrent second start: the partial unique
        # index refused the second open session. The check above is the common
        # path; this is the race.
        db.session.rollback()
        raise StocktakeConflict(
            description="a stocktake is already open — apply or cancel it first")
    return session


def _scope_holdings(session):
    """The in-scope holdings: a bin scope takes that bin's; a location scope
    takes every holding whose location matches — a bin's holdings inherit the
    bin's location (resync_bin_holdings keeps that true), so a location
    stocktake counts everything in its bins too."""
    q = db.session.query(ItemHolding).filter(
        ItemHolding.group_id == session.group_id)
    if session.scope_bin_id:
        q = q.filter(ItemHolding.bin_id == session.scope_bin_id)
    else:
        q = q.filter(ItemHolding.location_id == session.scope_location_id)
    return q.all()


def expected_items(session):
    """The items this session counts: the group's items placed in the scope
    right now, vault-aware (hidden items are absent while the vault is locked —
    vault.visible — so they can never leak into the expected or found lists),
    archived items excluded like every other item list."""
    item_ids = [h.item_id for h in _scope_holdings(session)]
    if not item_ids:
        return []
    return (vault.visible(db.session.query(Item))
            .filter(Item.group_id == session.group_id,
                    Item.id.in_(item_ids),
                    Item.archived.is_(False))
            .order_by(Item.name.asc(), Item.id.asc())
            .all())


def _scope_quantities(session):
    """What the system believes is in the scope: each item's summed in-scope
    holding quantity. Only in-scope holdings contribute, so an item that moved
    out mid-count is simply absent (and its entry is skipped at apply)."""
    sums = {}
    for h in _scope_holdings(session):
        sums[h.item_id] = sums.get(h.item_id, Decimal(0)) + (h.quantity or Decimal(0))
    return sums


def scope_out(session):
    """The session's scope as the UI names it."""
    if session.scope_bin_id:
        return {"kind": "bin", "id": session.scope_bin_id,
                "name": session.scope_bin.name if session.scope_bin else None}
    if session.scope_location_id:
        return {"kind": "location", "id": session.scope_location_id,
                "name": session.scope_location.name if session.scope_location else None}
    return {"kind": None, "id": None, "name": None}


def progress(session):
    """The session as one JSON payload: scope, status, timestamps, counts, the
    expected items with their entry state, and the discrepancy diff (counted
    vs recorded per item, in Decimal-exact arithmetic).

    Only expected items appear: an item that left the scope mid-count (moved
    out, hidden, archived) drops off the list, and apply skips its entry — the
    session counts the scope as it is now, not as it was at start. `recorded`
    is the summed in-scope holding quantity; a discrepancy is a found entry
    whose counted quantity differs from it."""
    expected = expected_items(session)
    entries = {e.item_id: e for e in session.entries}
    recorded = _scope_quantities(session)
    items, discrepancies = [], []
    found = missing = 0
    for item in expected:
        entry = entries.get(item.id)
        rec = recorded.get(item.id, Decimal(0))
        if entry is None:
            outcome, counted = None, None
        elif entry.outcome == "found":
            outcome, counted = "found", num(entry.counted_quantity)
            found += 1
        else:
            outcome, counted = "missing", None
            missing += 1
        items.append({"id": item.id, "name": item.name, "recorded": num(rec),
                      "outcome": outcome, "countedQuantity": counted})
        if (entry is not None and entry.outcome == "found"
                and entry.counted_quantity is not None
                and entry.counted_quantity != rec):
            discrepancies.append({"id": item.id, "name": item.name,
                                  "recorded": num(rec), "counted": counted,
                                  "delta": num(entry.counted_quantity - rec)})
    return {
        "id": session.id,
        "status": session.status,
        "scope": scope_out(session),
        "startedAt": iso(session.started_at),
        "finishedAt": iso(session.finished_at),
        "counts": {"expected": len(expected), "found": found, "missing": missing,
                   "notScanned": len(expected) - found - missing},
        "items": items,
        "discrepancies": discrepancies,
    }


def record(session, item, outcome, counted_quantity) -> StocktakeEntry:
    """Record one item's entry — a re-scan UPDATES the existing row (the
    uq_stocktake_entry_session_item index backs the upsert). The caller has
    settled: the session is open, the item is in the expected set, the outcome
    is valid, and the count passed _validate_quantity."""
    require_open(session)
    entry = (db.session.query(StocktakeEntry)
             .filter_by(session_id=session.id, item_id=item.id).first())
    if entry is None:
        entry = StocktakeEntry(session_id=session.id, item_id=item.id)
        db.session.add(entry)
    entry.outcome = outcome
    # A `missing` entry never carries a count: apply reads missing as "no
    # count", and a stray quantity on it must not become one.
    entry.counted_quantity = counted_quantity if outcome == "found" else None
    entry.recorded_at = utcnow()
    db.session.commit()
    return entry


def apply(session) -> None:
    """Write every found entry's counted quantity, then close the session
    (status=applied, finished_at).

    Each found entry with a NON-NULL count whose item is STILL in the expected
    set goes through items.py's _validate_quantity + _sync_holdings_from_item_
    form — the item-form write path — so a single-placement item takes the
    count and a multi-placement item keeps its per-holding quantities (that
    path ignores a form quantity by design; holdings own it). A NULL count or a
    `missing` outcome never writes anything — in particular never zeroes the
    item. Entries whose item left the scope mid-count are skipped, not guessed
    at: the count is of the scope as it is now."""
    require_open(session)
    # local: api↔services — the item write path lives in the API layer (the
    # precedent services/jobs.py's function-local import sets).
    from ..api.items import _sync_holdings_from_item_form, _validate_quantity
    expected = {i.id: i for i in expected_items(session)}
    for entry in db.session.query(StocktakeEntry).filter_by(session_id=session.id):
        if entry.outcome != "found" or entry.counted_quantity is None:
            continue
        item = expected.get(entry.item_id)
        if item is None:
            continue
        data = {"quantity": entry.counted_quantity}
        _validate_quantity(data)  # record-time already validated; belt and braces
        _sync_holdings_from_item_form(item, data)
    session.status = "applied"
    session.finished_at = utcnow()
    db.session.commit()


def cancel(session) -> None:
    """Close a session writing no quantity at all."""
    require_open(session)
    session.status = "cancelled"
    session.finished_at = utcnow()
    db.session.commit()


# ---- export ---------------------------------------------------------------

# The HB.* header discipline (csv_io): uppercase "HB."-prefixed columns. The
# sheet is one row per expected item — name, outcome, the in-scope recorded
# quantity, the counted quantity and the delta — so the finished count can be
# read in a spreadsheet or printed against a paper file.
EXPORT_HEADERS = [
    "HB.item_name",
    "HB.outcome",
    "HB.recorded_quantity",
    "HB.counted_quantity",
    "HB.delta",
]


def export_csv(session) -> str:
    """The finished count as an HB.* CSV sheet, one row per expected item.

    Only an APPLIED session has a count that was written; an open or cancelled
    one is refused (StocktakeConflict → 409), because exporting a count that
    was never applied would be guessing at what the household decided.

    Rows come from progress(), so the sheet matches what the user saw and
    applied: the LIVE expected set (an item that left the scope mid-count is
    absent; a hidden one never appears while the vault is locked), in the same
    name order. `recorded` is the in-scope holding quantity as it stands NOW —
    after an apply a written count IS the recorded quantity, and the sheet
    reports the state the apply left behind, not a snapshot. `counted`/`delta`
    are the entry's count and its difference from recorded, empty when nothing
    was counted (a missing or unscanned item).
    """
    if session.status != "applied":
        raise StocktakeConflict(
            description=f"this stocktake is {session.status} — export the "
                        "count of an applied stocktake")
    p = progress(session)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(EXPORT_HEADERS)
    for row in p["items"]:
        counted = row["countedQuantity"]
        delta = ""
        if counted is not None:
            # Decimal-exact difference: progress() hands out num()-serialised
            # values (int/float), and str() round-trips those losslessly for
            # Numeric(12, 3) quantities.
            delta = num(Decimal(str(counted)) - Decimal(str(row["recorded"])))
        writer.writerow([
            _csv_safe(row["name"]),          # formula-injection safe
            row["outcome"] or "not_scanned",
            row["recorded"],
            counted if counted is not None else "",
            delta,
        ])
    return out.getvalue()