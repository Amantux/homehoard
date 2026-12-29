"""Stocktake: count what is really in one location or bin, then put the counted
quantities on record in one step.

- A row is a PLACEMENT (ItemHolding), not an item. An item kept in two spots is
  two rows, and applying one leaves every placement outside the count alone.
- Nothing is assumed about a row nobody counted: it is never read as missing.
- A line remembers the quantity on record when it was counted. If the placement
  holds something else by the time the count is applied (restocked, moved, lent
  out), that is a CONFLICT: the apply writes nothing and names the rows.
- Checking an item out doesn't change its quantity, and the app doesn't know how
  many of it left. So a lent-out item is not expected in the place, can't be
  counted, and is never missing.
- Vault: every read goes through vault.visible, per request. A locked session sees
  no hidden row, total or conflict, and its apply leaves hidden lines unwritten
  (`skipped`, which only an unlocked session is shown).
- Missing sets the placement to 0 and keeps it, as setting an item's quantity to 0
  does. Items are never deleted here.
"""
import hashlib
from collections import defaultdict

from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import contains_eager, joinedload
from werkzeug.exceptions import Conflict, NotFound, UnprocessableEntity

from ..extensions import db
from ..models import Bin, Item, ItemHolding, QrTag, Stocktake, StocktakeLine
from ..timeutil import utcnow
from ..utils_validation import to_quantity
from . import vault
from .history import log_event
from .holdings import lock_items, resync_item

# A phone page and one transaction: past this, count the bins one at a time.
MAX_ROWS = 1000
# Finished counts kept per household, newest first.
KEEP_APPLIED = 20

NOT_IN_COUNT = "This item is not in this count."


def _countable(stocktake):
    """The placements this session may count. A bin's placements carry the bin's
    location (holdings.resync_bin_holdings), so a location covers its bins.
    Archived and sold items are no longer kept, so nobody is asked to find them."""
    place = (ItemHolding.bin_id == stocktake.bin_id if stocktake.bin_id
             else ItemHolding.location_id == stocktake.location_id)
    return vault.visible(
        db.session.query(ItemHolding).join(Item, Item.id == ItemHolding.item_id)
        .filter(place, Item.group_id == stocktake.group_id,
                Item.archived.is_(False), Item.sold_date.is_(None)))


def _visible_lines(stocktake):
    return (vault.visible(
        db.session.query(StocktakeLine).join(Item, Item.id == StocktakeLine.item_id)
        .filter(StocktakeLine.stocktake_id == stocktake.id))
        .options(contains_eager(StocktakeLine.item),
                 joinedload(StocktakeLine.holding).joinedload(ItemHolding.bin))
        .order_by(func.lower(Item.name), StocktakeLine.id).all())


def start(group_id, location_id=None, bin_id=None):
    """(count, created). The place's open count if it has one, so starting again
    resumes. The caller has checked that the place is the household's."""
    place = {"group_id": group_id, "location_id": location_id, "bin_id": bin_id}

    def existing():
        return db.session.query(Stocktake).filter_by(status="open", **place).first()

    found = existing()
    if found is not None:
        return found, False
    stocktake = Stocktake(**place)
    if _countable(stocktake).count() > MAX_ROWS:
        raise UnprocessableEntity(
            f"There are more than {MAX_ROWS} items here. Count its bins one at a time.")
    db.session.add(stocktake)
    try:
        db.session.commit()
    except IntegrityError:  # someone else started it since we looked
        db.session.rollback()
        found = existing()
        if found is None:
            raise Conflict("This place changed while the count was starting. Try again.")
        return found, False
    return stocktake, True


def lock_open(stocktake) -> None:
    """Serialise the writes on one count and refuse a finished one. The same no-op
    style of UPDATE as lock_item; it also moves the change cursor, so a second
    phone counting the same place sees this one's progress."""
    sid = stocktake.id
    locked = db.session.execute(
        update(Stocktake).where(Stocktake.id == sid, Stocktake.status == "open")
        .values(updated_at=utcnow()).execution_options(synchronize_session=False)).rowcount
    db.session.expire_all()
    if not locked:
        if db.session.get(Stocktake, sid) is None:
            raise NotFound()
        raise Conflict("This count has already been applied. To count again, start a new count.")


def _reason(line, holding):
    """Why this correction can't be written, or None. Only called for a line that
    would change something: a placement found as expected overwrites nothing."""
    from ..schemas.serializers import num  # local: schemas imports services
    # The item check: undoing a merge hands a placement to another item.
    if holding is None or holding.item_id != line.item_id:
        return "gone", "This item was moved, archived or removed after you counted it."
    if holding.item.checked_out:
        return "lent_out", "This item was lent out after you counted it."
    if holding.quantity != line.recorded_quantity:
        return "changed", (f"The quantity changed from {num(line.recorded_quantity)} to "
                           f"{num(holding.quantity)} after you counted it.")
    return None


def _state(stocktake):
    """(placements, lines, corrections to write, conflicts) for this session."""
    holdings = {h.id: h for h in
                _countable(stocktake)
                .options(contains_eager(ItemHolding.item).selectinload(Item.holdings),
                         contains_eager(ItemHolding.bin))
                .outerjoin(Bin, Bin.id == ItemHolding.bin_id)
                .order_by(func.lower(func.coalesce(Bin.name, "")), func.lower(Item.name),
                          ItemHolding.id)}
    lines = _visible_lines(stocktake)
    changes, conflicts = [], []
    for line in lines:
        if line.counted_quantity == line.recorded_quantity:
            continue
        why = _reason(line, holdings.get(line.holding_id))
        if why:
            conflicts.append((line, why))
        else:
            changes.append(line)
    return holdings, lines, changes, conflicts


def _revision(changes) -> str:
    """Names exactly the changes a review showed. Applying sends it back, so what
    is written is what was read: not what someone else has counted since, and not
    a shorter list because the vault closed in between."""
    parts = sorted(f"{c.id}:{c.recorded_quantity.normalize()}:{c.counted_quantity.normalize()}"
                   for c in changes)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def _change_out(line):
    from ..schemas.serializers import num
    bin_ = line.holding.bin if line.holding else None
    return {"lineId": line.id, "itemId": line.item_id, "name": line.item.name,
            "hidden": bool(line.item.hidden),
            "bin": bin_.name if bin_ else None, "from": num(line.recorded_quantity),
            "to": num(line.counted_quantity)}


def _conflict_out(line, why):
    code, message = why
    out = _change_out(line) | {"reason": code, "message": message}
    # Moved: the bin it is in now is not where it was counted.
    return out | {"bin": None} if code == "gone" else out


def line_out(line):
    from ..schemas.serializers import num
    return {"id": line.id, "counted": num(line.counted_quantity),
            "recorded": num(line.recorded_quantity)}


def progress(stocktake) -> dict:
    """Everything the page shows, for this session's view of the vault."""
    if stocktake.status != "open":
        lines = _visible_lines(stocktake)
        return {"counted": len(lines),
                "changes": [_change_out(x) for x in lines if x.applied],
                "skipped": [_change_out(x) for x in lines
                            if not x.applied and x.counted_quantity != x.recorded_quantity]}
    from ..schemas.serializers import num
    holdings, lines, changes, conflicts = _state(stocktake)
    by_holding = {x.holding_id: x for x in lines}
    codes = _codes(holdings.values())
    rows = [{
        "holdingId": h.id, "itemId": h.item_id, "name": h.item.name,
        "hidden": bool(h.item.hidden),
        "bin": h.bin.name if h.bin and not stocktake.bin_id else None,
        "recorded": num(h.quantity),
        "lentOut": h.item.checked_out,
        "lentTo": h.item.checked_out_to if h.item.checked_out else "",
        "otherPlaces": len(h.item.holdings) - 1,
        # What a scan of this item can read as, so the page matches a scan itself.
        # An unknown code is "not in this count" without asking the server anything.
        "codes": codes[h.item_id],
        "line": line_out(by_holding[h.id]) if h.id in by_holding else None,
    } for h in holdings.values()]
    here = [r for r in rows if not r["lentOut"]]
    return {"rows": rows, "total": len(here), "counted": sum(1 for r in here if r["line"]),
            "changes": [_change_out(x) for x in changes],
            "conflicts": [_conflict_out(x, why) for x, why in conflicts],
            "revision": _revision(changes)}


def _codes(holdings) -> dict:
    out = defaultdict(set)
    for h in holdings:
        if h.item.barcode:
            out[h.item_id].add(h.item.barcode)
    for tag in db.session.query(QrTag).filter(QrTag.item_id.in_(list({h.item_id for h in holdings}))):
        out[tag.item_id] |= {c for c in (tag.token, tag.code) if c}
    return defaultdict(list, {k: sorted(v) for k, v in out.items()})


def counted_lines(stocktakes) -> dict:
    """{count id: rows this session can see counted in it}, in one query."""
    return dict(vault.visible(
        db.session.query(StocktakeLine.stocktake_id, func.count(StocktakeLine.id))
        .join(Item, Item.id == StocktakeLine.item_id)
        .filter(StocktakeLine.stocktake_id.in_([s.id for s in stocktakes])))
        .group_by(StocktakeLine.stocktake_id).all())


def record(stocktake, holding_id, seen, counted=None):
    """Count one placement; counting it again replaces the line. `counted` None is
    "found as expected". `seen` is the quantity the person was shown: if the record
    has moved on since, they are told, not taken to have known. None when the placement isn't in this count: moved away,
    another household's and hidden all answer alike."""
    lock_open(stocktake)
    holding = _countable(stocktake).filter(ItemHolding.id == holding_id).first()
    if holding is None:
        return None
    if holding.item.checked_out:
        raise Conflict("This item is lent out, so you cannot count it here. "
                       "If it is back, check it in first.")
    if holding.quantity != seen:
        from ..schemas.serializers import num
        raise Conflict(f"The quantity here changed from {num(seen)} to {num(holding.quantity)} "
                       "during your count. Count this item again.")
    if counted is None and not holding.quantity:
        raise UnprocessableEntity("HomeHoard has 0 of these here. Enter how many you found.")
    line = (db.session.query(StocktakeLine)
            .filter_by(stocktake_id=stocktake.id, holding_id=holding.id).first())
    if line is None:
        line = StocktakeLine(stocktake_id=stocktake.id, holding_id=holding.id)
        db.session.add(line)
    line.item_id = holding.item_id
    line.recorded_quantity = holding.quantity
    line.counted_quantity = holding.quantity if counted is None else counted
    db.session.commit()
    return line


def clear_line(stocktake, line_id) -> bool:
    """Back to "not counted yet". False when there is no such line to this session."""
    lock_open(stocktake)
    line = db.session.get(StocktakeLine, line_id)
    if line is None or line.stocktake_id != stocktake.id or not vault.readable(line.item):
        return False
    db.session.delete(line)
    db.session.commit()
    return True


def apply(stocktake, revision) -> list:
    """Write every correction and close the count, or write nothing. Returns the
    conflicts that stopped it, empty when it was applied. All in one transaction:
    each item is locked before its quantity is read, as every stock write does."""
    lock_open(stocktake)
    lock_items({x.item_id for x in _visible_lines(stocktake)
                if x.counted_quantity != x.recorded_quantity})
    # The lock expired what was loaded: this reads what is there now.
    _, _, changes, conflicts = _state(stocktake)
    if conflicts:
        out = [_conflict_out(x, why) for x, why in conflicts]
        db.session.rollback()
        return out
    if revision != _revision(changes):
        db.session.rollback()
        raise Conflict("This count changed after you reviewed it. Check the changes, then apply.")
    items = {}
    for line in changes:
        # The count becoming the record, per placement: the event the timeline
        # shows — that placement's quantity, old -> new — in the apply's one
        # transaction. Every rollback above takes the event back with the count.
        log_event(db.session, line.item, "stocktake", field="quantity",
                  old=line.holding.quantity, new=line.counted_quantity)
        line.holding.quantity = line.counted_quantity
        line.applied = True
        items[line.item_id] = line.item
    for item in items.values():
        if to_quantity(sum(h.quantity for h in item.holdings)) is None:
            db.session.rollback()
            raise UnprocessableEntity("One of these counts makes a total that is too large for "
                                      "HomeHoard. Check the changes.")
        resync_item(item)  # total and primary place, and ends a snooze a refill settles
    stocktake.status, stocktake.finished_at = "applied", utcnow()
    db.session.flush()
    for old in (db.session.query(Stocktake)
                .filter_by(group_id=stocktake.group_id, status="applied")
                .order_by(Stocktake.finished_at.desc(), Stocktake.id).offset(KEEP_APPLIED)):
        db.session.delete(old)
    db.session.commit()
    return []


def discard(stocktake) -> None:
    lock_open(stocktake)
    db.session.delete(stocktake)
    db.session.commit()
