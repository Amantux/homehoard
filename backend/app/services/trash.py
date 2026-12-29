"""The Trash: a deleted item, bin or location can be put back for 30 days.

A delete takes a SNAPSHOT of the row and everything that goes with it, then really
deletes it. So no other query, export or total has to know about deleted things. A
restore writes the same rows back with the same ids: photos, QR codes and history
fit again. Rows are copied column by column from the models, so a column added later
is in the snapshot without anyone remembering it.

(Undo of a merge is something else: there the child rows still exist on the item that
was kept, and undo moves them. Here nothing exists, so everything is in the snapshot.)

Files stay on disk while their entry is here. Their Document rows do not, so nothing
can read them, and thumbnails.sweep_orphans asks trashed_files() before it removes one.

Vault: an entry of a hidden item is as absent as the item was (vault.visible_trash).
What a restore says must not give one away either: see the notices below.

The caller commits, then removes the files it was handed: a failed commit keeps them.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import DateTime, Numeric, delete, update
from sqlalchemy.exc import IntegrityError

from ..backup_guard import refuse_during_backup
from ..extensions import db
from ..models import (AiSuggestion, Attachment, Bin, CheckoutEntry, Document, Item,
                      ItemField, ItemHolding, Label, Location, MaintenanceEntry, QrTag,
                      ShoppingListItem, Stocktake, StocktakeLine, TrashEntry, User, utcnow)
from . import thumbnails, vault
from .holdings import ensure_holding, lock_items, resync_item

_LOGGER = logging.getLogger("homehoard.trash")

RETENTION_DAYS = 30
# Per household, so deletes can't fill the disk. The oldest go first. An undone import
# may go above it (see trash_item).
MAX_ENTRIES = 1000


class RestoreConflict(Exception):
    """The snapshot cannot be written back. Its message is curated and safe to show."""


# ---- rows <-> JSON ----------------------------------------------------------

def _dump(row) -> dict:
    out = {}
    for col in row.__table__.columns:
        value = getattr(row, col.key)
        if isinstance(value, datetime):
            value = value.isoformat()
        elif isinstance(value, Decimal):
            value = str(value)
        out[col.key] = value
    return out


def _load(model, data, **fixed):
    """The row again. A column this version no longer has is dropped, and one it has
    gained since gets its default."""
    values = {}
    for col in model.__table__.columns:
        if col.key not in data:
            continue
        value = data[col.key]
        if value is not None and isinstance(col.type, DateTime):
            value = datetime.fromisoformat(value)
        elif value is not None and isinstance(col.type, Numeric) and col.type.asdecimal:
            value = Decimal(value)
        values[col.key] = value
    return model(**{**values, **fixed})


def _add_all(model, rows, **fixed) -> None:
    for data in rows:
        db.session.add(_load(model, data, **fixed))
    db.session.flush()


def _locked(model, obj_id):
    """The row, locked and read again (as holdings.lock_item: a no-op UPDATE, the first
    write), or None if another request deleted it meanwhile."""
    db.session.execute(
        update(model).where(model.id == obj_id)
        .values(group_id=model.group_id, updated_at=model.updated_at)
        .execution_options(synchronize_session=False))
    db.session.expire_all()
    return db.session.get(model, obj_id)


def _attached(attachments) -> dict:
    return {"attachments": [_dump(a) for a in attachments],
            "documents": [_dump(a.document) for a in attachments if a.document]}


def _delete_with_files(row, attachments) -> None:
    # One flush: an attachment goes with its document and with its owner, and two
    # flushes would delete that row twice.
    with db.session.no_autoflush:
        for a in attachments:
            if a.document:
                db.session.delete(a.document)
        db.session.delete(row)
    db.session.flush()


# ---- into the Trash ---------------------------------------------------------

def trash_item(item, user, make_room=True):
    """Move an item to the Trash. Returns (entry, files to remove after the commit), or
    None if it has just been deleted by someone else.

    ``make_room=False``: destroy nothing if the Trash is full. The undo of an import can add
    hundreds of entries in one tap, and must not cost that many older ones for good. (It can't
    refuse or warn instead: "full" would count the entries of hidden items.)"""
    item = _locked(Item, item.id)
    if item is None:
        return None
    atts = [*item.attachments, *(a for e in item.maintenance_entries for a in e.attachments)]
    payload = {
        "item": _dump(item),
        "fields": [_dump(f) for f in item.fields],
        "holdings": [_dump(h) for h in item.holdings],
        "maintenance": [_dump(m) for m in item.maintenance_entries],
        "checkouts": [_dump(c) for c in item.checkout_entries],
        **_attached(atts),
        "tags": [_dump(t) for t in db.session.query(QrTag).filter_by(item_id=item.id)],
        "suggestions": [_dump(s) for s in db.session.query(AiSuggestion).filter_by(item_id=item.id)],
        "lines": [_dump(x) for x in db.session.query(StocktakeLine).filter_by(item_id=item.id)],
        "shopping": [_dump(s)
                     for s in db.session.query(ShoppingListItem).filter_by(item_id=item.id)],
        "labelIds": [lbl.id for lbl in item.labels],
        "childIds": [c.id for c in item.children],
        # Nobody was told of a hidden parent, so a restore can't say that it has gone.
        "parentHidden": bool(item.parent and item.parent.hidden),
    }
    if item.hidden:
        # A cluster's label and rationale were written about all its members. With this one
        # gone nothing would mark them as about a hidden item.
        for s in db.session.query(AiSuggestion).filter_by(group_id=item.group_id, kind="cluster"):
            if vault.about_hidden(s, {item.id}):
                db.session.delete(s)
    entry = _entry("item", item, payload, user, hidden=bool(item.hidden))
    _delete_with_files(item, atts)
    return entry, _over_the_limit(entry.group_id) if make_room else []


def _subtree(loc) -> list:
    """The location and everything below it, parents first."""
    out, seen, queue = [], set(), [loc]
    while queue:
        node = queue.pop(0)
        if node.id not in seen:
            seen.add(node.id)
            out.append(node)
            queue.extend(node.children)
    return out


def trash_place(kind, place, user):
    """Move a bin, or a location with its sub-locations and bins, to the Trash. The items
    in it stay. Returns as trash_item does."""
    from ..api.lookup import location_path_str  # local: api <-> services

    place = _locked(Location if kind == "location" else Bin, place.id)
    if place is None:
        return None

    def placed():
        locs = _subtree(place) if kind == "location" else []
        bins = [b for loc in locs for b in loc.bins] if kind == "location" else [place]
        rows = (db.session.query(ItemHolding)
                .filter(db.or_(ItemHolding.location_id.in_([loc.id for loc in locs]),
                               ItemHolding.bin_id.in_([b.id for b in bins])))
                .order_by(ItemHolding.id).all())
        return locs, bins, rows

    lock_items({h.item_id for h in placed()[2]})
    locs, bins, holdings = placed()                  # again: the lock expired what was read
    loc_ids, bin_ids = [loc.id for loc in locs], [b.id for b in bins]

    placements, notes = [], {}
    for h in holdings:
        note = ""
        # A locked session was never shown a hidden item in here and can't be asked about
        # it, so the item keeps the place in its notes, for whoever unlocks.
        if not vault.readable(h.item):
            base = h.bin.location if h.bin else h.location
            where = " › ".join(p for p in (location_path_str(base), h.bin.name if h.bin else "") if p)
            note = f"Was in {where} until that was deleted."
            if note not in notes.setdefault(h.item_id, []):
                notes[h.item_id].append(note)
        placements.append({"holdingId": h.id, "itemId": h.item_id, "note": note,
                           "locationId": h.location_id, "binId": h.bin_id})
        if h.bin_id in bin_ids:
            h.bin_id = None
        if h.location_id in loc_ids:
            h.location_id = None
        placements[-1]["left"] = h.location_id       # where the delete leaves it
    affected = {h.item for h in holdings}
    for item in affected:
        for note in notes.get(item.id, ()):
            item.notes = f"{item.notes}\n{note}".strip()

    atts = [a for b in bins for a in b.attachments]
    counts = (db.session.query(Stocktake)
              .filter(db.or_(Stocktake.location_id.in_(loc_ids), Stocktake.bin_id.in_(bin_ids))).all())
    payload = {
        "locations": [_dump(loc) for loc in locs],
        "bins": [_dump(b) for b in bins],
        **_attached(atts),
        "tags": [_dump(t) for t in db.session.query(QrTag).filter(
            db.or_(QrTag.location_id.in_(loc_ids), QrTag.bin_id.in_(bin_ids)))],
        "stocktakes": [_dump(s) for s in counts],
        "lines": [_dump(x) for s in counts for x in s.lines],
        "placements": placements,
    }
    entry = _entry(kind, place, payload, user)
    _delete_with_files(place, atts)
    for item in affected:
        db.session.expire(item)
        resync_item(item)
    return entry, _over_the_limit(entry.group_id)


def _entry(kind, row, payload, user, hidden=False) -> TrashEntry:
    entry = TrashEntry(kind=kind, name=row.name or "", target_id=row.id, hidden=hidden,
                       payload=json.dumps(payload), deleted_by_id=user.id, group_id=row.group_id)
    db.session.add(entry)
    return entry


# ---- looking ----------------------------------------------------------------

def entries(gid):
    """The household's entries that this session may see, newest first."""
    return (vault.visible_trash(db.session.query(TrashEntry))
            .filter(TrashEntry.group_id == gid)
            .order_by(TrashEntry.deleted_at.desc(), TrashEntry.id))


def trashed_files() -> set:
    """Names of the files that entries, of any household, still hold."""
    return {os.path.basename(p) for (raw,) in db.session.query(TrashEntry.payload)
            for p in _paths(json.loads(raw))}


def _paths(payload) -> list:
    return [d["path"] for d in payload.get("documents", ()) if d.get("path")]


# ---- for good ---------------------------------------------------------------

def _claim(entry_id) -> bool:
    """Take the entry out of the Trash. Only one caller gets True, so a restore and a
    purge at the same moment can't both have it: the files would go and the item stay."""
    refuse_during_backup()  # a bulk delete bypasses before_flush
    return db.session.execute(
        delete(TrashEntry).where(TrashEntry.id == entry_id)
        .execution_options(synchronize_session=False)).rowcount == 1


def destroy(found) -> tuple[int, list]:
    """Delete entries for good. Returns (how many, files to remove after the commit)."""
    count, paths = 0, []
    for entry in found:
        held = _paths(json.loads(entry.payload))
        if _claim(entry.id):
            count += 1
            paths += held
        db.session.expunge(entry)
    return count, paths


def _over_the_limit(gid) -> list:
    """One entry came in, so at most one goes: the oldest. If an undone import took the
    Trash above the limit, the 30 days bring it down again."""
    mine = db.session.query(TrashEntry).filter_by(group_id=gid)
    if mine.count() <= MAX_ENTRIES:
        return []
    return destroy(mine.order_by(TrashEntry.deleted_at, TrashEntry.id.desc()).limit(1).all())[1]


def purge_expired(now=None) -> int:
    """Delete for good what has been in the Trash for 30 days, in every household. The
    worker calls it; it commits."""
    cutoff = (now or utcnow()).replace(tzinfo=None) - timedelta(days=RETENTION_DAYS)
    total = 0
    while True:
        batch = (db.session.query(TrashEntry).filter(TrashEntry.deleted_at <= cutoff)
                 .order_by(TrashEntry.deleted_at).limit(100).all())
        if not batch:
            return total
        count, paths = destroy(batch)
        db.session.commit()
        thumbnails.unlink_files(paths)
        total += count


# ---- and back ---------------------------------------------------------------

def restore(entry) -> dict | None:
    """Write the entry back. None if it is not in the Trash any more. Raises
    RestoreConflict, and the caller rolls back, if it can't be written."""
    kind, gid, target = entry.kind, entry.group_id, entry.target_id
    payload = json.loads(entry.payload)
    if not _claim(entry.id):
        return None
    db.session.expunge(entry)
    # The restore is a change of its own: without a new time the change cursor stands still
    # and other open pages do not show the row.
    root = payload["item"] if kind == "item" else payload[kind + "s"][0]
    root["updated_at"] = utcnow().isoformat()
    try:
        notices = (_restore_item if kind == "item" else _restore_place)(kind, gid, payload)
        db.session.flush()
    except IntegrityError as exc:
        _LOGGER.warning("restore of %s %s refused by the database", kind, target)
        raise RestoreConflict("HomeHoard could not restore this. It is still in the Trash. "
                              "Try again.") from exc
    return {"kind": kind, "id": target, "notices": notices}


def _mine(model, obj_id, gid):
    row = db.session.get(model, obj_id) if obj_id else None
    return row if row is not None and row.group_id == gid else None


def _restore_tags(tags, gid, notices) -> None:
    """Its QR codes and barcodes, but one that something else has now stays there. A code
    on a hidden item reads as free while locked, as when a tag is made (api/qrtags.py)."""
    lost = 0
    for data in tags:
        if any(vault.readable_tags(gid, c) for c in {data["code"], data["token"]} if c):
            lost += 1
            continue
        try:
            with db.session.begin_nested():
                db.session.add(_load(QrTag, data, group_id=gid))
        except IntegrityError:   # a token is unique across every household
            lost += 1
    if lost:
        notices.append("Something else now uses one of its codes, so that code was not restored."
                       if lost == 1 else
                       f"Something else now uses {lost} of its codes, so those codes were not restored.")


def _restore_files(payload, gid) -> None:
    _add_all(Document, payload["documents"], group_id=gid)
    _add_all(Attachment, payload["attachments"])


def _restore_lines(lines, gid) -> None:
    """What was counted, where the count and the item both still exist."""
    for data in lines:
        if _mine(Stocktake, data["stocktake_id"], gid) and _mine(Item, data["item_id"], gid):
            holding = _mine(ItemHolding, data["holding_id"], gid)
            db.session.add(_load(StocktakeLine, data, holding_id=holding.id if holding else None))
    db.session.flush()


def _restore_shopping(payload, gid) -> None:
    """The queue entries, with the item back so their FK has something to hold.
    A member who has since left the household leaves their `added_by` null
    rather than blocking the restore — the row is the household's, not the
    account's (cf. ShoppingListItem). An entry trashed before the queue
    existed carries no `shopping` key; there is nothing to put back."""
    rows = payload.get("shopping") or []
    if not rows:
        return
    known = {user_id for (user_id,) in db.session.query(User.id)}
    for data in rows:
        if data.get("added_by_id") not in known:
            data["added_by_id"] = None
    _add_all(ShoppingListItem, rows, group_id=gid)


def _above(row) -> set:
    """The ids of a row and of everything it is inside."""
    seen = set()
    while row is not None and row.id not in seen:
        seen.add(row.id)
        row = row.parent
    return seen


def _restore_item(_kind, gid, payload) -> list:
    from ..api.items import _allocate_asset_id  # local: api <-> services
    from ..schemas.serializers import _fmt_asset

    notices = []
    row = payload["item"]

    def place(location_id, bin_id):
        """The place now: a bin may have moved since, or it may be gone."""
        b, loc = _mine(Bin, bin_id, gid), _mine(Location, location_id, gid)
        if b:
            return {"location_id": b.location_id, "bin_id": b.id}
        return {"location_id": loc.id if loc else None, "bin_id": None}

    parent = _mine(Item, row["parent_id"], gid)
    if row["parent_id"] and not payload["parentHidden"] and not vault.readable(parent):
        # The same words for one that is hidden now and one that is gone.
        notices.append("The item that contained it is not available now.")
    item = _load(Item, row, group_id=gid, parent_id=parent.id if parent else None,
                 **place(row["location_id"], row["bin_id"]))
    try:
        with db.session.begin_nested():
            db.session.add(item)
            db.session.flush()
    except IntegrityError:
        _allocate_asset_id(item, gid)
        # No reason: the item that has the old one may be hidden.
        notices.append(f"It has a new asset ID: {_fmt_asset(item.asset_id)}.")

    places = [(h["location_id"], h["bin_id"], place(h["location_id"], h["bin_id"]))
              for h in payload["holdings"]]
    for data, (_, _, now) in zip(payload["holdings"], places):
        db.session.add(_load(ItemHolding, data, group_id=gid, **now))
    if any((loc or b) and not (now["location_id"] or now["bin_id"]) for loc, b, now in places):
        notices.append("Its old place no longer exists. Select a new place for it.")
    elif any(b and not now["bin_id"] for _, b, now in places):
        notices.append("Its old bin no longer exists. The item is in the location of that bin.")
    _add_all(ItemField, payload["fields"])
    _add_all(MaintenanceEntry, payload["maintenance"])
    _add_all(CheckoutEntry, payload["checkouts"])
    _restore_files(payload, gid)
    _add_all(AiSuggestion, payload["suggestions"], group_id=gid)
    _restore_lines(payload["lines"], gid)
    _restore_shopping(payload, gid)
    _restore_tags(payload["tags"], gid, notices)

    labels = (db.session.query(Label)
              .filter(Label.id.in_(payload["labelIds"]), Label.group_id == gid).all())
    item.labels = labels
    if len(labels) < len(payload["labelIds"]):
        notices.append("Some of its labels no longer exist.")

    # What was inside it, unless that has a new parent by now or would close a circle.
    above = _above(item)
    for child in (_mine(Item, c, gid) for c in payload["childIds"]):
        if child is not None and child.parent_id is None and child.id not in above:
            child.parent_id = item.id
    db.session.flush()
    db.session.expire(item)
    if item.holdings:
        resync_item(item)
    else:
        ensure_holding(item)
    return notices


def _restore_place(kind, gid, payload) -> list:
    notices = []
    root = payload["locations" if kind == "location" else "bins"][0]
    outer = _mine(Location, root["parent_id" if kind == "location" else "location_id"], gid)
    if kind == "location":
        if root["parent_id"] and outer is None:
            notices.append("The location that contained it no longer exists. It is now at the top level.")
        for data in payload["locations"]:            # parents first
            fixed = {"parent_id": outer.id if outer else None} if data is root else {}
            _add_all(Location, [data], group_id=gid, **fixed)
        _add_all(Bin, payload["bins"], group_id=gid)
    else:
        if root["location_id"] and outer is None:
            notices.append("Its old location no longer exists. Select a new location for it.")
        _add_all(Bin, [root], group_id=gid, location_id=outer.id if outer else None)
    _restore_files(payload, gid)
    _add_all(Stocktake, payload["stocktakes"], group_id=gid)
    _restore_lines(payload["lines"], gid)
    _restore_tags(payload["tags"], gid, notices)

    # The items that were in it, if they still have no other place. What is said counts
    # only the ones this session may see.
    lock_items({p["itemId"] for p in payload["placements"]})
    back, stayed = {}, {}
    for p in payload["placements"]:
        h = _mine(ItemHolding, p["holdingId"], gid)
        if h is None:
            continue
        if h.bin_id is not None or h.location_id not in (None, p["left"]):
            stayed[h.item_id] = h.item
            continue
        b = _mine(Bin, p["binId"], gid)
        h.bin_id = b.id if b else None
        h.location_id = b.location_id if b else p["locationId"]
        if p["note"]:
            h.item.notes = "\n".join(x for x in h.item.notes.split("\n") if x != p["note"])
        back[h.item_id] = h.item
    db.session.flush()
    for item in back.values():
        db.session.expire(item)
        resync_item(item)
    n = len(vault.readable_items(back.values()))
    if n:
        notices.append("1 item is back in it." if n == 1 else f"{n} items are back in it.")
    n = len(vault.readable_items(stayed.values()))
    if n:
        notices.append("1 item has another place now and stays there." if n == 1 else
                       f"{n} items have another place now and stay there.")
    return notices
