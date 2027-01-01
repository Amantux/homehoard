import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, request, jsonify, abort, current_app
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from ..extensions import db, limiter
from ..models import (Item, ItemField, ItemHolding, Label, Location, Bin,
                      Attachment, MaintenanceEntry, CheckoutEntry, QrTag, StocktakeLine)
from ..auth import login_required, current_group, current_user
from ._scoping import get_owned_or_404
from ._validation import abort_fields, json_body, snooze_until
from ..schemas.serializers import event_out, item_out, item_summary, num
from ..services.completeness import missing_clause, normalize_gap
from ..services.history import log_event
from ..services.holdings import ensure_holding, lock_item, resync_item, primary_holding
from .lookup import item_where, item_word_match, location_path_str
from .trash import trashed
from ..services import money, resolve, trash
from ..services import vault
from ..timeutil import as_utc

bp = Blueprint("items", __name__)


def _sync_holdings_from_item_form(item, data):
    """Reflect item-form edits to location/bin/quantity into the holdings, then
    resync the denormalized total + primary. Single-placement items stay fully
    editable via the item form; with multiple placements the holdings own the
    quantity (edit them via the placements UI), so a form quantity is ignored."""
    if not item.holdings:
        ensure_holding(item)
        return
    if "locationId" in data or "binId" in data:
        primary = primary_holding(item)
        if primary:
            primary.location_id = item.location_id
            primary.bin_id = item.bin_id
    # `is not None`, not just `in data`: a JS form serialiser sends null for an
    # untouched field, and writing None onto the NOT NULL holding either 500s
    # (SQLite) or (post-resync) zeroes the item. _validate_quantity already
    # skips None the same way, so an explicit null leaves the quantity as-is.
    if data.get("quantity") is not None and len(item.holdings) == 1:
        item.holdings[0].quantity = data["quantity"]
    resync_item(item)


def _get(item_id) -> Item:
    item = get_owned_or_404(Item, item_id)
    if not vault.readable(item):
        abort(404)
    return item


# The item's editable fields, as the history diffs them: payload key -> the item
# attribute holding it. The four calendar dates read as YYYY-MM-DD days (a date has
# no time of day, and the log shows what the form shows); the placements and labels
# read as the names they have, looked up by id so the diff sees what the write just
# set in this same transaction, not a relationship left holding the old row.
_EDIT_FIELDS = {
    "name": "name",
    "description": "description",
    "notes": "notes",
    "serialNumber": "serial_number",
    "modelNumber": "model_number",
    "manufacturer": "manufacturer",
    "barcode": "barcode",
    "purchaseFrom": "purchase_from",
    "soldTo": "sold_to",
    "soldNotes": "sold_notes",
    "warrantyDetails": "warranty_details",
    "quantity": "quantity",
    "purchasePrice": "purchase_price",
    "soldPrice": "sold_price",
    "minQuantity": "min_quantity",
    "targetQuantity": "target_quantity",
    "insured": "insured",
    "archived": "archived",
    "hidden": "hidden",
    "syncChildLocations": "sync_child_locations",
    "lifetimeWarranty": "lifetime_warranty",
    "purchaseDate": "purchase_date",
    "soldDate": "sold_date",
    "warrantyExpires": "warranty_expires",
    "expiresOn": "expires_on",
}
_EDIT_DATES = frozenset({"purchaseDate", "soldDate", "warrantyExpires", "expiresOn"})
_EDIT_PLACES = ("locationId", "binId", "parentId", "labelIds")


def _edit_value(item, key):
    """One editable field's current value, as the history logs it."""
    if key in _EDIT_DATES:
        return _day(getattr(item, _EDIT_FIELDS[key]))
    if key in _EDIT_FIELDS:
        return getattr(item, _EDIT_FIELDS[key])
    if key == "locationId":
        place = db.session.get(Location, item.location_id) if item.location_id else None
        return place.name if place else None
    if key == "binId":
        place = db.session.get(Bin, item.bin_id) if item.bin_id else None
        return place.name if place else None
    if key == "parentId":
        parent = db.session.get(Item, item.parent_id) if item.parent_id else None
        return parent.name if parent else None
    if key == "labelIds":
        names = sorted(label.name for label in item.labels)
        return ", ".join(names) if names else None
    return None


def _edit_before(item, data):
    """What the fields this request touches hold right now, read the way the history
    reads them — taken before _apply writes, so the diff afterwards knows what each
    field was."""
    return {key: _edit_value(item, key)
            for key in (*_EDIT_FIELDS, *_EDIT_PLACES) if key in data}


def _log_field_changes(item, before):
    """One 'edit' event per field the write actually changed — through the one writer,
    in the write's own transaction. A write that changed nothing logs nothing: a PUT
    that resends the item as it is adds no entry to the log."""
    for key, old in before.items():
        new = _edit_value(item, key)
        if new != old:
            log_event(db.session, item, "edit", field=key, old=old, new=new)


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _next_asset_id(group_id) -> int:
    top = (
        db.session.query(Item.asset_id)
        .filter_by(group_id=group_id)
        .order_by(Item.asset_id.desc())
        .first()
    )
    return (top[0] if top and top[0] else 0) + 1


def _allocate_asset_id(item, gid):
    """Allocate the per-group asset id with retry: a bare max()+1 races two
    concurrent creates to the same value, and the partial unique index rejects
    the loser. add() happens INSIDE the savepoint so a conflict rolls back
    cleanly, then we re-read the max and try again. Shared by create_item and
    undo_merge (which recreates a deleted item)."""
    for _ in range(8):
        item.asset_id = _next_asset_id(gid)
        try:
            with db.session.begin_nested():
                db.session.add(item)
                db.session.flush()
            return
        except IntegrityError:
            continue
    abort(409, description="HomeHoard could not assign an asset ID. Try again.")


def _require_owned(model, obj_id, gid):
    """Return obj_id only if it names a row in this group; else 404. Guards against
    binding an item to another household's location / bin / parent item (IDOR): the
    FK alone would accept a cross-group id and item_out would then leak its name."""
    if not obj_id:
        return None
    row = db.session.get(model, obj_id)
    if row is None or row.group_id != gid:
        abort(404)
    # parentId: binding to a hidden item would confirm it exists, and the response
    # would then name it.
    if model is Item and not vault.readable(row):
        abort(404)
    return obj_id


def _refuse_parent_cycle(item) -> None:
    """422 if the parent just set leads back to this item. Only as far up as this session
    can read: stopping at a hidden item says nothing about it."""
    seen, node_id = {item.id}, item.parent_id
    while node_id:
        if node_id in seen:
            abort(422, description="An item cannot be inside itself.")
        seen.add(node_id)
        node = db.session.get(Item, node_id)
        node_id = node.parent_id if vault.readable(node) else None


def _validate_money(data: dict) -> None:
    """422 on a NaN/Infinity price. money.to_money would quietly store it as 0,
    which turns a client bug into silently wrong valuations; like quantity, a
    non-finite number is refused outright. Other junk keeps to_money's lenient
    default (unchanged behaviour)."""
    for key in ("purchasePrice", "soldPrice"):
        value = data.get(key)
        if value is None or value == "" or isinstance(value, bool):
            continue
        try:
            finite = Decimal(str(value)).is_finite()
        except InvalidOperation:
            continue
        if not finite:
            abort(422, description=f"{key} must be a finite number")
        if money.is_negative(value):
            abort(422, description=f"{key} must not be negative")


def _validate_quantity(data: dict) -> None:
    """Validate/normalise data["quantity"] in place, like the holdings API's
    _positive_qty. Both the item form (_apply) and create_item wrote it RAW
    onto item.quantity and the single placement's holding, so a negative
    produced negative inventory valuations in money.total and a non-numeric
    value 500'd in resync_item's sum() (and errored the Float column on
    Postgres). Called on every item write path."""
    from ..utils_validation import QTY_TOO_LARGE, quantity_too_large, to_quantity
    # Junk in these two means "not tracked" (positive_or_none), but a real number that is
    # too large would then vanish without a word.
    for key, label in (("minQuantity", "Restock at"), ("targetQuantity", "Restock to")):
        if quantity_too_large(data.get(key)):
            text = f"“{label}” is too large. Enter 999,999,999 or less."
            abort_fields({key: text}, text)
    if "quantity" not in data or data["quantity"] is None:
        return
    # to_quantity refuses NaN/Infinity (they slip past `< 0` and then 500 or
    # serialize as the invalid-JSON token Infinity), more than 3 decimal places
    # and > 999999999.999 — the Numeric(12, 3) column would otherwise round.
    q = to_quantity(data["quantity"])
    if quantity_too_large(data["quantity"]):
        abort_fields({"quantity": QTY_TOO_LARGE}, QTY_TOO_LARGE)
    if q is None or q < 0:
        abort_fields({"quantity": "Enter 0 or more, with at most 3 decimal places."},
                     "quantity must be a non-negative number with at most 3 decimal places")
    data["quantity"] = q


def _cascade_child_locations(parent, seen):
    """Move a synced container's children to wherever it just went, honouring the
    `sync_child_locations` promise. Recurses through a child only when that child
    is ALSO synced (its own subtree follows it), cycle-guarded so a malformed
    parent chain can't loop forever."""
    if parent.id in seen:
        return
    seen.add(parent.id)
    for child in parent.children:
        child.location_id = parent.location_id
        child.bin_id = parent.bin_id
        # ItemHolding is the placement source of truth; item.location_id only
        # mirrors the primary holding. Move the primary holding too and resync,
        # exactly as a normal item-form move does — otherwise the next resync
        # reverts the child from its stale holding.
        ph = primary_holding(child)
        if ph is None:
            ensure_holding(child)  # mirrors the placement just set
        else:
            ph.location_id = parent.location_id
            ph.bin_id = parent.bin_id
        resync_item(child)
        if child.sync_child_locations:
            _cascade_child_locations(child, seen)


def _refuse_hide_without_passphrase(data: dict, gid) -> None:
    """409 before anything is written, with what to do about it (see vault.can_hide)."""
    if data.get("hidden") and not vault.can_hide(vault.group_for(gid)):
        abort(409, description=vault.NO_PASSPHRASE)


def _apply(item: Item, data: dict):
    # Only the step INTO the vault: an item that is already hidden stays editable.
    if not item.hidden:
        _refuse_hide_without_passphrase(data, item.group_id)
    _validate_money(data)
    _validate_quantity(data)  # normalises in place; _sync sees the clean value
    # Remember where the item was, so a synced move can pull its children along.
    _old_place = (item.location_id, item.bin_id)
    simple = {
        "name": "name",
        "description": "description",
        "notes": "notes",
        "quantity": "quantity",
        "insured": "insured",
        "archived": "archived",
        "hidden": "hidden",
        "syncChildLocations": "sync_child_locations",
        "serialNumber": "serial_number",
        "modelNumber": "model_number",
        "manufacturer": "manufacturer",
        "barcode": "barcode",
        "purchasePrice": "purchase_price",
        "purchaseFrom": "purchase_from",
        "soldPrice": "sold_price",
        "soldTo": "sold_to",
        "soldNotes": "sold_notes",
        "lifetimeWarranty": "lifetime_warranty",
        "warrantyDetails": "warranty_details",
    }
    # Money fields are quantized to 2dp on the way in rather than assigned raw:
    # a client sending 19.999 (or "19.99") should be stored as a clean Decimal,
    # not whatever the driver makes of it.
    _MONEY_FIELDS = {"purchase_price", "sold_price"}
    for key, attr in simple.items():
        if key in data and data[key] is not None:
            value = money.to_money(data[key]) if attr in _MONEY_FIELDS else data[key]
            setattr(item, attr, value)
    # barcode is String(64); a pasted 2D/QR value would overflow it on Postgres.
    if item.barcode and len(item.barcode) > 64:
        item.barcode = item.barcode[:64]

    # Consumables policy: applied on PRESENCE (an explicit null CLEARS the
    # threshold — "stop tracking this"), unlike the simple map which skips None.
    from ..utils_validation import positive_or_none
    for key, attr in {"minQuantity": "min_quantity",
                      "targetQuantity": "target_quantity"}.items():
        if key in data:
            setattr(item, attr, positive_or_none(data[key]))

    for key, attr in {
        "purchaseDate": "purchase_date",
        "soldDate": "sold_date",
        "warrantyExpires": "warranty_expires",
        "expiresOn": "expires_on",
    }.items():
        if key in data:
            setattr(item, attr, _parse_dt(data[key]))

    gid = item.group_id
    if "locationId" in data:
        item.location_id = _require_owned(Location, data["locationId"], gid)
    if "binId" in data:
        item.bin_id = _require_owned(Bin, data["binId"], gid)
    # An item lives in a bin OR directly in a location. When it's in a bin, its
    # location is inherited from (and kept in sync with) that bin.
    if item.bin_id:
        b = db.session.get(Bin, item.bin_id)  # already ownership-checked above
        if b:  # defensive: a dangling bin_id (no FK enforcement on SQLite) → skip
            item.location_id = b.location_id
    # A synced container that actually moved drags its children (and, through
    # their own flags, deeper descendants) to the same place.
    if item.sync_child_locations and (item.location_id, item.bin_id) != _old_place:
        _cascade_child_locations(item, set())
    if "parentId" in data:
        item.parent_id = _require_owned(Item, data["parentId"], gid)
        _refuse_parent_cycle(item)

    if "labelIds" in data:
        labels = (
            db.session.query(Label)
            .filter(Label.id.in_(data["labelIds"] or []),
                    Label.group_id == item.group_id)
            .all()
        )
        item.labels = labels

    if "fields" in data:
        item.fields.clear()
        for f in data["fields"] or []:
            item.fields.append(
                ItemField(
                    name=f.get("name", ""),
                    type=f.get("type", "text"),
                    text_value=f.get("textValue", ""),
                    number_value=f.get("numberValue", 0) or 0,
                    boolean_value=f.get("booleanValue", False),
                    time_value=_parse_dt(f.get("timeValue")),
                )
            )


@bp.get("/items")
@login_required
def list_items():
    args = request.args
    def _int(name, default):
        try:
            return int(args.get(name, default) or default)
        except (TypeError, ValueError):
            return default

    page = max(1, _int("page", 1))
    # Clamp page size: never unbounded (pageSize<=0 would dump the whole table
    # → memory DoS / excessive data exposure). Upper bound covers the internal
    # "load many for a picker" callers without allowing an attacker to ask for
    # millions of rows. Non-numeric input falls back to the default (no 500).
    per_page = min(max(1, _int("pageSize", 50)), 1000)
    q = db.session.query(Item).filter_by(group_id=current_group().id)
    # Vault: hidden items are absent unless this session is unlocked.
    # ?onlyHidden=true lists what is in the vault — and goes through the vault
    # too, so while locked it is an empty list. Getting items back means
    # unlocking first (the passphrase is the whole point); a locked vault that
    # still lists its contents is not locked.
    if args.get("onlyHidden", "false").lower() == "true":
        q = vault.visible(q.filter(Item.hidden.is_(True)))
    else:
        q = vault.visible(q)

    location_ids = args.getlist("locations")
    if location_ids:
        if args.get("includeSubLocations", "false").lower() == "true":
            # As a location page shows them: what is anywhere in the place, also an
            # item whose main place is somewhere else.
            from .locations import sub_locations  # local: avoids an import cycle
            inside = set()
            for loc in db.session.query(Location).filter(
                    Location.group_id == current_group().id, Location.id.in_(location_ids)):
                inside |= {loc.id, *(row[0] for row in sub_locations(loc))}
            q = q.filter(Item.holdings.any(ItemHolding.location_id.in_(inside)))
        else:
            q = q.filter(Item.location_id.in_(location_ids))

    bin_ids = args.getlist("bins")
    if bin_ids:
        q = q.filter(Item.bin_id.in_(bin_ids))

    label_ids = args.getlist("labels")
    if label_ids:
        negate = args.get("negateTags", "false").lower() == "true"
        if negate:
            q = q.filter(~Item.labels.any(Label.id.in_(label_ids)))
        else:
            q = q.filter(Item.labels.any(Label.id.in_(label_ids)))

    if args.get("includeArchived", "false").lower() != "true":
        q = q.filter(Item.archived.is_(False))

    # Data-completeness: ?missing=<gap> narrows the list to the items lacking
    # that key fact — the read-side counterpart of the report's per-field missing
    # counts. The report links each gap here; an unrecognized gap filters nothing.
    missing = normalize_gap(args.get("missing") or "")
    if missing:
        clause = missing_clause(missing)
        if clause is not None:
            q = q.filter(clause)

    # ?createdFrom=&createdTo= (both included): what one import added.
    for name, keeps in (("createdFrom", Item.created_at.__ge__), ("createdTo", Item.created_at.__le__)):
        if args.get(name):
            try:
                when = as_utc(datetime.fromisoformat(args[name].replace("Z", "+00:00")))
            except ValueError:
                abort_fields({name: "must be an ISO-8601 date-time"})
            q = q.filter(keeps(when.replace(tzinfo=None)))

    # ?expiring=true: the dashboard's "expired or expiring" row lands here —
    # the same clause the digest and HA summary use, soonest first.
    expiring = args.get("expiring", "false").lower() == "true"
    if expiring:
        from ..services.alerts import expiring_clause
        from ..services.report_dates import today_local
        q = q.filter(expiring_clause(today_local(current_group())))

    # The text search comes last: ?similar=true (the Items page) runs the same query
    # again when the exact text finds nothing: with the palette's word matcher, then with
    # the typo matcher that the palette and MCP use for "did you mean". All look only at
    # rows this session can see, so a hidden item that matches exactly gives the same
    # answer as no item at all.
    search = (args.get("q") or "")
    similar = False
    if search:
        like = f"%{search}%"
        every = q
        q = every.filter(db.or_(Item.name.ilike(like), Item.description.ilike(like),
                                Item.search_text.ilike(like), Item.barcode.ilike(like)))
    total = q.count()
    if (search.strip() and not total
            and args.get("similar", "false").lower() == "true"):
        q = every.filter(item_word_match(search))
        total = q.count()
        if not total:
            names = [{"id": i, "name": name}
                     for i, name in every.with_entities(Item.id, Item.name)]
            q = every.filter(Item.id.in_([row["id"] for row in resolve.near(search, names)]))
            total = q.count()
        similar = total > 0

    order_col = {
        "name": Item.name,
        "createdAt": Item.created_at,
        "updatedAt": Item.updated_at,
        "purchasePrice": Item.purchase_price,
        "assetId": Item.asset_id,
        "expiresOn": Item.expires_on,
    }.get(args.get("orderBy", "name"), Item.name)
    descending = args.get("order", "asc").lower() == "desc" or (
        args.get("orderBy") in ("createdAt", "updatedAt")
        and "order" not in args
    )
    # Item.id (unique) as a tie-breaker: order_col alone (e.g. non-unique name) makes
    # paginated OFFSET/LIMIT results non-deterministic — rows can repeat or vanish
    # across pages when sort keys collide.
    if expiring and "orderBy" not in args:
        order_col, descending = Item.expires_on, False
    order = order_col.desc() if descending else order_col.asc()
    if order_col is Item.expires_on:
        order = order.nulls_last()  # an item with no date sorts after every dated one
    q = q.order_by(order, Item.id.asc())
    # Eager-load everything item_summary touches, so the list is a constant number of
    # queries instead of N+1 across attachments/holdings/labels/location/bin per row.
    q = q.options(
        selectinload(Item.attachments),
        selectinload(Item.holdings),
        selectinload(Item.labels),
        selectinload(Item.location),
        selectinload(Item.bin).selectinload(Bin.location),
        selectinload(Item.bin).selectinload(Bin.attachments),
    )
    if per_page > 0:
        q = q.offset((page - 1) * per_page).limit(per_page)
    items = q.all()
    return jsonify(
        {
            "items": [item_summary(i) for i in items],
            "page": page,
            "pageSize": per_page,
            "total": total,
            "similar": similar,  # these are near matches: nothing matched the text itself
        }
    )


# The calendar-date fields a merge fills on the keeper from the source, as
# (payload key, column). Shared by merge_items and undo_merge.
_MERGE_FILL_DATES = (("warrantyExpires", "warranty_expires"),
                     ("expiresOn", "expires_on"))


def _day(value):
    """A stored calendar date (UTC midnight) as the YYYY-MM-DD _apply accepts."""
    return value.date().isoformat() if value else None


@bp.post("/items/<item_id>/merge")
@login_required
def merge_items(item_id):
    """Fold a duplicate item INTO this one (the Duplicates view's action).

    Two same-named items split quantities, thresholds and history — the restock
    list then lies about both. The merge MOVES the source's holdings (so both
    placements survive, and resync_item derives the summed quantity from them —
    holdings stay the source of truth), unions labels, carries attachments,
    maintenance and checkout history, then deletes the source row. Both items
    must be this group's and vault-readable; merging an item with itself is a
    caller bug, not a no-op.
    """
    keep = _get(item_id)                       # group + vault guarded
    data = json_body()
    source = db.session.get(Item, str(data.get("sourceId") or ""))
    if (source is None or source.group_id != current_group().id
            or not vault.readable(source)):
        abort(404)                             # absent and hidden look identical
    if source.id == keep.id:
        return jsonify({"error": "cannot merge an item into itself"}), 422
    if source.hidden and not keep.hidden:
        # The keeper would carry the hidden item's quantity, notes, photos and
        # history into plain view (HH-09); the chat merge preview refuses the same.
        # Only reachable while the vault is unlocked.
        return jsonify({"error": "The duplicate is a hidden item, and the item to keep is "
                                 "not. A merge shows the hidden details to everyone. "
                                 "To merge them, hide the item to keep first."}), 409

    # Its QR codes: a code printed for the duplicate should open the item it went into,
    # and the row cascades with the source otherwise.
    tags = db.session.query(QrTag).filter_by(item_id=source.id).all()

    # Snapshot the source BEFORE anything moves: the merge deletes its row, so
    # this payload is the only road back. Same shape POST /items accepts (the
    # vault/versions precedent — restore is "apply this payload", no bespoke
    # logic), plus the ids of the child rows that are about to MOVE to the
    # keeper, so undo re-parents those same rows back instead of duplicating.
    undo = {
        "keepId": keep.id,
        "source": {
            "name": source.name,
            # Or undoing the merge of a hidden item would bring it back in plain view.
            "hidden": source.hidden,
            "description": source.description,
            "notes": source.notes,
            "serialNumber": source.serial_number,
            "modelNumber": source.model_number,
            "manufacturer": source.manufacturer,
            "barcode": source.barcode,
            "minQuantity": source.min_quantity,
            "targetQuantity": source.target_quantity,
            "labelIds": [lbl.id for lbl in source.labels],
            "locationId": source.location_id,
            "binId": source.bin_id,
            # Calendar dates, in the YYYY-MM-DD form the date inputs send.
            "warrantyExpires": _day(source.warranty_expires),
            "expiresOn": _day(source.expires_on),
        },
        "moved": {
            "holdingIds": [h.id for h in source.holdings],
            "attachmentIds": [a.id for a in source.attachments],
            "maintenanceIds": [m.id for m in source.maintenance_entries],
            "checkoutIds": [ce.id for ce in source.checkout_entries],
            "qrTagIds": [t.id for t in tags],
        },
    }

    # Move children through the RELATIONSHIPS, never by mutating item_id: these
    # collections cascade delete-orphan, so a row whose FK was repointed but
    # which still sits in source.<collection> gets DELETED with the source —
    # the merge silently destroying exactly what it promised to carry.
    # append ALONE: back_populates re-parents the row and drops it from the
    # source's collection in one step. An explicit remove() first marks the row
    # as a delete-orphan before the append can save it ("Instance has been
    # deleted" — found the hard way), and repointing item_id directly leaves it
    # in source's collection where the source's deletion cascades over it.
    for h in list(source.holdings):
        keep.holdings.append(h)
    for lbl in source.labels:
        if lbl not in keep.labels:
            keep.labels.append(lbl)
    for a in list(source.attachments):
        keep.attachments.append(a)
    for m_entry in list(source.maintenance_entries):
        keep.maintenance_entries.append(m_entry)
    for ce in list(source.checkout_entries):
        keep.checkout_entries.append(ce)
    for tag in tags:
        tag.item = keep
    # And its stocktake lines: they are about placements that just moved, and would
    # go with the source row, losing what was counted without a word.
    for line in db.session.query(StocktakeLine).filter_by(item_id=source.id):
        line.item = keep
    # Notes/details: keep's win; fill blanks from the source so data isn't lost.
    for attr in ("description", "notes", "manufacturer", "model_number",
                 "serial_number", "barcode"):
        if not getattr(keep, attr) and getattr(source, attr):
            setattr(keep, attr, getattr(source, attr))
    if keep.min_quantity is None and source.min_quantity is not None:
        keep.min_quantity = source.min_quantity
        keep.target_quantity = source.target_quantity
    # Dates the same way: keep's win, a blank is filled from the source — its
    # stock and its warranty paperwork now live on the keeper, so dropping the
    # date would silence an expiry alert. A lifetime warranty has no end date to
    # fill. Each fill is recorded so undo can take it back off the keeper, or
    # the keeper would go on alerting for a date that left with the source.
    undo["filled"] = {}
    for key, attr in _MERGE_FILL_DATES:
        if attr == "warranty_expires" and keep.lifetime_warranty:
            continue
        if getattr(keep, attr) is None and getattr(source, attr) is not None:
            setattr(keep, attr, getattr(source, attr))
            undo["filled"][key] = _day(getattr(source, attr))

    db.session.flush()
    db.session.delete(source)
    resync_item(keep)                          # quantity + primary from holdings
    # Two became one, recorded on the survivor: the log names what was folded in.
    # The source's own log leaves with its row, as everything else about it does.
    log_event(db.session, keep, "merge", new=undo["source"]["name"])
    db.session.commit()
    payload = item_out(keep)
    payload["undo"] = undo
    return jsonify(payload)


@bp.post("/items/undo-merge")
@login_required
def undo_merge():
    """Reverse a merge, from the ``undo`` payload the merge response returned.

    Recreates the source item from its snapshot (through the same _apply writer
    every create/update uses, so ownership checks and validation are not
    re-implemented), then re-parents the child rows the merge MOVED back onto
    it — the same rows, not copies, so history survives. Every moved row must
    still hang off the keeper; anything missing or already moved means the
    payload is stale (replayed, or the keeper changed since) and the whole undo
    is refused with a 409 before anything is touched. A payload naming another
    household's keeper is a 404 like any other foreign item.
    """
    data = json_body()
    src = data.get("source") or {}
    moved = data.get("moved") or {}
    if not data.get("keepId") or not isinstance(src, dict) or not src.get("name"):
        abort(422, description="This is not a valid undo-merge payload.")

    keep = db.session.get(Item, str(data["keepId"]))
    if (keep is None or keep.group_id != current_group().id
            or not vault.readable(keep)):
        # The keeper itself is gone — the moved rows went with it (delete-orphan),
        # so there is nothing left to move back. Another household's id, a hidden
        # keeper and a missing one all answer identically: a different status would
        # say which ids exist.
        return jsonify({"error": "There is nothing to undo. The item that you "
                                 "kept no longer exists."}), 404

    # Verify EVERY moved row still belongs to the keeper before mutating
    # anything: a replayed undo (rows already back on the recreated source) or
    # a keeper edited since the merge must refuse cleanly, not half-restore.
    stale = (jsonify({"error": "Nothing was restored. This merge is already undone, "
                               "or the merged item changed after the merge."}),
             409)
    collected = {}
    for model, key in ((ItemHolding, "holdingIds"), (Attachment, "attachmentIds"),
                       (MaintenanceEntry, "maintenanceIds"),
                       (CheckoutEntry, "checkoutIds"), (QrTag, "qrTagIds")):
        rows = []
        for rid in moved.get(key) or []:
            row = db.session.get(model, str(rid))
            if row is None or row.item_id != keep.id:
                return stale
            rows.append(row)
        collected[key] = rows

    # Reached only if the vault was reset after the merge. The restored item would be
    # hidden with nothing to show it again, so the owner sets a passphrase first.
    if src.get("hidden") and not vault.can_hide(vault.group_for(keep.group_id)):
        abort(409, description="Nothing was restored. The merged item was hidden, and there "
                               "is no vault passphrase now. A household owner must first set "
                               "one: on the Items page, select Set vault passphrase. Then "
                               "undo the merge again.")
    item = Item(name=src.get("name", ""), group_id=keep.group_id)
    _allocate_asset_id(item, keep.group_id)    # adds + flushes inside a savepoint
    # The snapshot is in the exact shape _apply accepts, so restore IS apply.
    # _apply owns the ownership checks: a snapshot naming another group's
    # location/bin 404s, foreign labelIds are filtered out.
    _apply(item, src)

    # Re-parent the moved rows back via the RELATIONSHIP, append ALONE — these
    # collections cascade delete-orphan (see merge_items above for the scars).
    for h in collected["holdingIds"]:
        item.holdings.append(h)
    for a in collected["attachmentIds"]:
        item.attachments.append(a)
    for m_entry in collected["maintenanceIds"]:
        item.maintenance_entries.append(m_entry)
    for ce in collected["checkoutIds"]:
        item.checkout_entries.append(ce)
    for tag in collected["qrTagIds"]:
        tag.item = item

    # Take back the dates the merge filled onto the keeper — unless the keeper's
    # date has been edited since, which is the user's, not the merge's.
    filled = data.get("filled") if isinstance(data.get("filled"), dict) else {}
    for key, attr in _MERGE_FILL_DATES:
        if key in filled and _day(getattr(keep, attr)) == filled[key]:
            setattr(keep, attr, None)

    resync_item(item)                          # quantity + primary from holdings
    resync_item(keep)                          # keeper shrinks back
    db.session.commit()
    return jsonify(item_out(item)), 201


@bp.post("/restock/<item_id>/restocked")
@login_required
def restock_restocked(item_id):
    """Record a purchase from the restock list: "I bought N" ADDS N to on-hand.

    N is the body's {quantity} (how many were bought: > 0, same to_quantity rules
    as every other quantity write), or the current suggestedQuantity when absent.

    - Several holdings: 409, before anything else. One tap never guesses which
      placement got the stock; the row falls back to a link to the item page.
    - One holding: added to it. No holding: ensure_holding mirrors the current
      quantity into one first, then the purchase is added, so it counts once.
    - No policy, not low, or archived (not on the list): 422.

    Returns the item's restock_state after the purchase, plus `bought` and
    `previousOnHand`: the values the UI's Undo needs, exact rather than recomputed
    from floats on the client.
    """
    from ..services.restock import restock_state
    from ..utils_validation import QTY_TOO_LARGE, quantity_too_large, to_quantity

    # One purchase at a time per item, each judged on what the last one left, so
    # simultaneous taps can't each write "the count I read + N" and lose all but
    # one behind a 200. It must come before anything reads the item. A no-op UPDATE
    # because it locks on both backends: the row on Postgres, the database's write
    # lock on SQLite (where with_for_update does nothing). A refusal rolls it back.
    db.session.execute(
        update(Item)
        .where(Item.id == item_id, Item.group_id == current_group().id)
        .values(group_id=Item.group_id)
        .execution_options(synchronize_session=False))

    item = _get(item_id)
    if len(item.holdings) > 1:
        abort(409, description="This item is stocked in several places. To change the quantity, edit placements.")

    state = restock_state(item)
    if state is None:
        abort(422, description="This item no longer has a Min quantity, so it is "
                               "not on the restock list.")
    if item.archived or not state["isLow"]:
        abort(422, description="This item is no longer on the restock list. It "
                               "is no longer low, or it was archived.")

    # An explicit null means "not given", as in _validate_quantity. Unlike there,
    # 0 is refused: buying nothing is not a purchase. The suggestion goes through
    # to_quantity too, because restock_state hands it back as a JSON int/float.
    raw = json_body().get("quantity")
    bought = to_quantity(state["suggestedQuantity"] if raw is None else raw)
    if quantity_too_large(raw):
        abort_fields({"quantity": QTY_TOO_LARGE}, QTY_TOO_LARGE)
    if bought is None or bought <= 0:
        abort(422, description="quantity must be a positive number with at most "
                               "3 decimal places")

    ensure_holding(item)
    previous = _add_purchase(item, item.holdings[0], bought, "restock")
    db.session.commit()

    return jsonify({**restock_state(item), "bought": num(bought),
                    "previousOnHand": num(previous)})


def _add_purchase(item, holding, bought, kind):
    """Add what was bought to one placement and log it as a ``kind`` event
    ("purchase" or "restock") — the item's total, old -> new. Returns what the
    placement held before. The caller holds the item's lock and commits."""
    from ..utils_validation import to_quantity

    previous = holding.quantity
    total = to_quantity(previous + bought)
    if total is None:
        abort(422, description="This quantity is too large for HomeHoard. Enter "
                               "a smaller quantity.")
    before_total = item.quantity
    holding.quantity = total
    resync_item(item)
    # Bought: the snooze ends with the purchase, in the same commit — a stale
    # snooze must never mask the NEXT low-stock round.
    item.snoozed_until = None
    log_event(db.session, item, kind, field="quantity",
              old=before_total, new=item.quantity)
    return previous


@bp.post("/items/<item_id>/purchase")
@login_required
def purchase_item(item_id):
    """Record "I bought N" for ANY item, on the restock list or not: N is added to the
    place where the item is kept. Body: {"quantity": N, "holdingId"?: a placement}.

    An item kept in several places needs holdingId. Without it this is a 409 that
    changes nothing and lists the ``places``, so the caller can ask which one."""
    from ..utils_validation import QTY_TOO_LARGE, quantity_too_large, to_quantity

    lock_item(_get(item_id))
    item = _get(item_id)  # as the last writer left it
    data = json_body()
    bought = to_quantity(data.get("quantity"))
    if quantity_too_large(data.get("quantity")):
        abort_fields({"quantity": QTY_TOO_LARGE}, QTY_TOO_LARGE)
    if bought is None or bought <= 0:
        abort(422, description="quantity must be a positive number with at most "
                               "3 decimal places")
    ensure_holding(item)
    if data.get("holdingId"):
        holding = next((h for h in item.holdings if h.id == data["holdingId"]), None)
        if holding is None:
            abort(404)
    elif len(item.holdings) > 1:
        places = [{"holdingId": h.id, "where": item_where(h), "quantity": num(h.quantity)}
                  for h in sorted(item.holdings, key=lambda h: (-(h.quantity or 0), h.id))]
        db.session.rollback()
        return jsonify({"error": "This item is stocked in several places. Select one.",
                        "places": places}), 409
    else:
        holding = item.holdings[0]
    _add_purchase(item, holding, bought, "purchase")
    db.session.commit()
    return jsonify({"id": item.id, "name": item.name, "bought": num(bought),
                    "quantity": num(item.quantity), "where": item_where(holding)})


@bp.get("/restock")
@login_required
def restock():
    """Consumables at/below their min threshold, with a suggested buy amount.
    The policy lives in services/restock.py, shared with the HA summary and the
    notifier digest so all three agree on what "running low" means.

    include_snoozed: this is the app's list — a snoozed row stays (the UI dims
    it, from snoozedUntil) rather than vanishing; only the push surfaces drop it."""
    from ..services.restock import restock_suggestions
    items = restock_suggestions(current_group().id, include_snoozed=True)
    return jsonify({"items": items, "total": len(items)})


@bp.post("/items/<item_id>/snooze")
@login_required
def snooze_item(item_id):
    """Quiet this item's LOW-STOCK attention until a calendar day. Body:
    {"until": "YYYY-MM-DD"}, a day after the household's today; the row is back
    ON that day. While it is snoozed the digest, the HA summary and the to-do
    list go quiet on its low stock; /restock keeps it, carrying snoozedUntil.
    A checkout has its own snooze (POST /items/<id>/checkout/snooze), so this
    never quiets a late loan. Buying it, or a stock edit that takes it off the
    list, ends the snooze too."""
    item = _get(item_id)  # group-scoped + vault-guarded: hidden reads as absent
    item.snoozed_until = snooze_until(json_body(), current_group())
    db.session.commit()
    return jsonify(item_out(item))


@bp.delete("/items/<item_id>/snooze")
@login_required
def unsnooze_item(item_id):
    """Clear the snooze. Idempotent: an item that is not snoozed answers the
    same 200 with snoozedUntil null."""
    item = _get(item_id)
    item.snoozed_until = None
    db.session.commit()
    return jsonify(item_out(item))


@bp.post("/items")
@login_required
def create_item():
    data = json_body()
    _validate_money(data)
    _validate_quantity(data)
    gid = current_group().id
    # Here as well as in _apply: on SQLite the asset-id savepoint below commits the new
    # row when it is released, so a refusal after it would leave the item behind.
    _refuse_hide_without_passphrase(data, gid)
    bin_id = _require_owned(Bin, data.get("binId"), gid)
    location_id = _require_owned(Location, data.get("locationId"), gid)
    if bin_id:
        b = db.session.get(Bin, bin_id)  # owned (checked above)
        location_id = b.location_id  # inherit the bin's location
    item = Item(
        name=data.get("name", ""),
        description=data.get("description", ""),
        quantity=1 if data.get("quantity") in (None, "") else data["quantity"],  # 0 is real
        barcode=(data.get("barcode") or "")[:64],
        group_id=gid,
        location_id=location_id,
        bin_id=bin_id,
    )
    _allocate_asset_id(item, gid)
    # Everything else goes through the SAME writer PUT/PATCH use, so create and
    # update accept an identical field set. Before this, a create that sent
    # parentId, syncChildLocations, serialNumber, purchasePrice, warranty dates,
    # labels or custom fields silently dropped them and returned 201 — the caller
    # believed the data was stored. _apply also owns the ownership checks
    # (_require_owned) and the money quantization, so none of that is duplicated
    # here. It runs after the asset-id allocation because it needs a flushed item.
    _apply(item, data)
    ensure_holding(item)  # start with one placement mirroring this location/bin
    db.session.commit()
    return jsonify(item_out(item)), 201


@bp.get("/items/<item_id>")
@login_required
def get_item(item_id):
    return jsonify(item_out(_get(item_id)))


@bp.get("/items/<item_id>/events")
@login_required
def item_events(item_id):
    """The item's history, newest first: what changed, from what to what, by whom.

    The item-detail answer for the log, scoping and all: _get means an unknown id,
    another group's item, a trashed item and a hidden item while the vault is
    locked are all the 404 the item itself answers with — the history is no more
    readable than the item it belongs to. A read-only key reads it like any other
    GET, since read-only is enforced centrally for safe methods (auth.py).
    """
    item = _get(item_id)
    return jsonify([event_out(e) for e in
                    sorted(item.events, key=lambda e: (e.created_at, e.id),
                           reverse=True)])


@bp.put("/items/<item_id>")
@login_required
def update_item(item_id):
    item = _get(item_id)
    data = json_body()
    before = _edit_before(item, data)
    _apply(item, data)
    _sync_holdings_from_item_form(item, data)
    _log_field_changes(item, before)
    db.session.commit()
    return jsonify(item_out(item))


@bp.patch("/items/<item_id>")
@login_required
def patch_item(item_id):
    item = _get(item_id)
    data = json_body()
    before = _edit_before(item, data)
    _apply(item, data)
    _sync_holdings_from_item_form(item, data)
    _log_field_changes(item, before)
    db.session.commit()
    return jsonify(item_out(item))


@bp.delete("/items/<item_id>")
@login_required
def delete_item(item_id):
    """Moves it to the Trash for 30 days (services/trash.py). The trash id is in a header."""
    return trashed(trash.trash_item(_get(item_id), current_user()))


@bp.get("/items/<item_id>/path")
@login_required
def item_path(item_id):
    """Breadcrumb path from root location down to the item."""
    item = _get(item_id)
    path = []
    loc = item.location
    chain = []
    while loc is not None:
        chain.append({"id": loc.id, "name": loc.name, "type": "location"})
        loc = loc.parent
    path.extend(reversed(chain))
    path.append({"id": item.id, "name": item.name, "type": "item"})
    return jsonify(path)


def _placement_of(item):
    """Where an item currently lives, as a ('bin'|'location', id, name, where)
    tuple — or None if it's unplaced."""
    if item.bin_id and item.bin:
        loc = location_path_str(item.bin.location) if item.bin.location else ""
        return ("bin", item.bin_id, item.bin.name, loc)
    if item.location_id and item.location:
        loc = location_path_str(item.location.parent) if item.location.parent else ""
        return ("location", item.location_id, item.location.name, loc)
    return None


def _popular_placements(gid, limit):
    """Fallback when nothing similar is found: the most-populated places.

    Item counts are eager-loaded (one query per collection, not per row), and
    the ancestor path is only walked for the top-N that are actually returned.
    """
    bins = (
        db.session.query(Bin)
        .options(selectinload(Bin.items))
        .filter_by(group_id=gid)
        .all()
    )
    locs = (
        db.session.query(Location)
        .options(selectinload(Location.items))
        .filter_by(group_id=gid)
        .all()
    )
    # Counted through the vault: a place whose only items are hidden must not
    # be suggested while locked (its name and count would reveal them).
    scored = [("bin", b, sum(1 for i in b.items if vault.readable(i))) for b in bins]
    scored += [("location", loc, sum(1 for i in loc.items if vault.readable(i)))
               for loc in locs]
    scored = [t for t in scored if t[2]]
    scored.sort(key=lambda t: t[2], reverse=True)

    out = []
    for kind, obj, count in scored[:limit]:
        where = (
            location_path_str(obj.location) if kind == "bin" and obj.location
            else location_path_str(obj.parent) if kind == "location" and obj.parent
            else ""
        )
        out.append({"type": kind, "id": obj.id, "name": obj.name, "where": where,
                    "count": count, "samples": [], "basis": "popular"})
    return out


def _placement_suggestions(gid, name, label_ids, exclude_id, limit):
    """Rank places to put an item by where *similar* items already live.

    Similarity = the item name shares a word with an existing item's name,
    description, manufacturer, model, or a label — or they share a label id.
    Falls back to the most-populated places when nothing matches.
    """
    tokens = [t for t in re.split(r"[^a-z0-9]+", (name or "").lower()) if len(t) >= 3]
    conds = []
    for t in tokens:
        like = f"%{t}%"
        conds.extend([
            Item.name.ilike(like),
            Item.description.ilike(like),
            Item.search_text.ilike(like),
            Item.manufacturer.ilike(like),
            Item.model_number.ilike(like),
            Item.labels.any(Label.name.ilike(like)),
        ])
    if label_ids:
        conds.append(Item.labels.any(Label.id.in_(label_ids)))

    agg = {}
    if conds:
        q = vault.visible(db.session.query(Item).filter(Item.group_id == gid))
        if exclude_id:
            q = q.filter(Item.id != exclude_id)
        for item in q.filter(db.or_(*conds)).all():
            placement = _placement_of(item)
            if placement is None:
                continue
            kind, pid, pname, where = placement
            entry = agg.setdefault(
                (kind, pid),
                {"type": kind, "id": pid, "name": pname, "where": where,
                 "count": 0, "samples": [], "basis": "similar"},
            )
            entry["count"] += 1
            if len(entry["samples"]) < 3 and item.name not in entry["samples"]:
                entry["samples"].append(item.name)

    results = sorted(agg.values(), key=lambda e: e["count"], reverse=True)[:limit]
    if not results:
        results = _popular_placements(gid, limit)
    return results


@bp.get("/items/suggest-placement")
@login_required
def suggest_placement():
    """Suggest bins/locations to put a (possibly not-yet-created) item, based
    on where similar items already live. Powers the create flow and the HA MCP
    ``suggest_placement`` tool."""
    args = request.args
    label_ids = [x for x in args.get("labels", "").split(",") if x]
    limit = max(1, min(int(args.get("limit", 3) or 3), 10))
    suggestions = _placement_suggestions(
        current_group().id,
        args.get("name", ""),
        label_ids,
        args.get("exclude") or None,
        limit,
    )
    return jsonify({"suggestions": suggestions})


@bp.get("/items/fields")
@login_required
def custom_field_names():
    names = (
        vault.visible(db.session.query(ItemField.name)
                      .join(Item, Item.id == ItemField.item_id))
        .filter(Item.group_id == current_group().id)
        .distinct()
        .all()
    )
    return jsonify(sorted({n[0] for n in names}))


@bp.get("/items/fields/values")
@login_required
def custom_field_values():
    field = request.args.get("field")
    q = (
        vault.visible(db.session.query(ItemField.text_value)
                      .join(Item, Item.id == ItemField.item_id))
        .filter(Item.group_id == current_group().id)
    )
    if field:
        q = q.filter(ItemField.name == field)
    return jsonify(sorted({v[0] for v in q.distinct().all() if v[0]}))


def _describe_fields(item):
    return {"name": item.name, "manufacturer": item.manufacturer,
            "model_number": item.model_number}


_SEARCH_TEXT_MAX = 600  # keep search_text bounded (LLM/web output is untrusted)


def _apply_description(item, result):
    """Store the web-searched description as search_text (+ keywords), capped."""
    text = result["description"]
    if result.get("keywords"):
        text = f"{text} {' '.join(result['keywords'])}"
    item.search_text = text.strip()[:_SEARCH_TEXT_MAX]


@bp.post("/items/<item_id>/describe")
@limiter.limit("20/minute")
@login_required
def describe_item(item_id):
    """Look the item up online (Ollama web search) and store a short searchable
    description. Returns the description + sources, or 4xx when unavailable."""
    from ..services import enrich

    item = _get(item_id)
    if not enrich.enabled():
        return jsonify({"error": "Web search is not set up. Open Tools → AI provider, "
                                 "then enter an “Ollama web search key”."}), 409
    result = enrich.describe(_describe_fields(item))
    if not result:
        return jsonify({"error": "The web search found no description for this item."}), 422
    _apply_description(item, result)
    db.session.commit()
    return jsonify({"searchText": item.search_text, "description": result["description"],
                    "keywords": result.get("keywords", []),
                    "sources": result.get("sources", [])})


_BARCODE_RE = re.compile(r"[0-9A-Za-z-]{1,64}")


@bp.get("/items/identify/<code>")
@limiter.limit("30/minute")
@login_required
def identify_item(code):
    """Identify an unknown product barcode online (product DB → Open Food Facts →
    Ollama web-search) so the UI can prefill a new item. Returns a suggestion
    {name, brand, barcode, source} or not_found; 409 when barcode lookup is off."""
    from ..services.barcode import identify_barcode

    if not _BARCODE_RE.fullmatch(code):
        return jsonify({"error": "This barcode is not valid."}), 400
    if not current_app.config.get("BARCODE_LOOKUP"):
        return jsonify({"status": "disabled",
                        "error": "Barcode lookup is off. To turn it on, open the "
                                 "HomeHoard configuration in Home Assistant and turn on "
                                 "“Online barcode lookup”."}), 409
    hit = identify_barcode(code)
    if not hit:
        return jsonify({"status": "not_found", "code": code})
    return jsonify({"status": "suggestion", "code": code, "suggestion": hit})
