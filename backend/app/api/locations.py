from flask import Blueprint, request, jsonify
from sqlalchemy import func
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Bin, Location, Item, ItemHolding
from ..auth import login_required, current_group
from ._scoping import get_owned_or_404
from ._validation import clean_name, json_body, list_limit
from ..schemas.serializers import item_summary, location_out, location_tree, num
from ..services import vault
from .lookup import location_path_str

bp = Blueprint("locations", __name__)


def _get(location_id):
    loc = get_owned_or_404(Location, location_id)
    return loc


def _validate_parent(parent_id, moving=None):
    """Return (parent_id_or_None, error_or_None) for a proposed parent.

    Rejects a parent in another group, a location as its own parent, and any
    parent that sits below ``moving`` (which would create a cycle / orphan the
    subtree from the tree roots).
    """
    if not parent_id:
        return None, None
    parent = db.session.get(Location, parent_id)
    if not parent or parent.group_id != current_group().id:
        return None, "The parent location does not exist."
    if moving is not None:
        node, seen = parent, set()
        while node is not None and node.id not in seen:
            if node.id == moving.id:
                return None, "You cannot move a location into one of its own sub-locations."
            seen.add(node.id)
            node = node.parent
    return parent_id, None


@bp.get("/locations")
@login_required
def list_locations():
    """Locations in this group (bare array). ``?filterChildren=true`` keeps
    top-level only; ``?limit=`` caps the result (1..1000, default 1000;
    non-integer → 400)."""
    filter_children = request.args.get("filterChildren", "false").lower() == "true"
    # Eager-load the collections location_out lists so a list of N locations
    # stays a handful of queries, not ~2N lazy loads. Counts come from
    # _holding_counts, never from loading every holding row.
    q = (
        db.session.query(Location)
        .filter_by(group_id=current_group().id)
        .options(
            selectinload(Location.children),
            selectinload(Location.bins),
        )
    )
    # Filter in SQL (was a post-query list filter) so ?limit applies to the
    # rows actually returned.
    if filter_children:
        q = q.filter(Location.parent_id.is_(None))
    locs = q.order_by(Location.name, Location.id).limit(list_limit()).all()
    counts = _holding_counts(locs)
    return jsonify([location_out(loc, with_items=False, counts=counts) for loc in locs])


def _holding_counts(locs):
    """Readable-holding counts per location and per bin, one grouped COUNT
    each. Same visibility as ``vault.readable_holdings``: the holding's ITEM
    must exist and, unless this session is unlocked, not be hidden."""
    loc_ids = [loc.id for loc in locs]
    bin_ids = [b.id for loc in locs for b in loc.bins]
    out = {"location": {}, "bin": {}}
    for key, col, ids in (("location", ItemHolding.location_id, loc_ids),
                          ("bin", ItemHolding.bin_id, bin_ids)):
        if not ids:
            continue
        q = (db.session.query(col, func.count(ItemHolding.id))
             .join(Item, Item.id == ItemHolding.item_id)
             .filter(col.in_(ids)))
        out[key] = dict(vault.visible(q).group_by(col).all())
    return out


@bp.get("/locations/tree")
@login_required
def tree():
    # One query for the whole household, then a parent → children map, so the
    # tree costs the same number of queries at 3 locations as at 300.
    locs = db.session.query(Location).filter_by(group_id=current_group().id).all()
    children = {}
    for loc in locs:
        children.setdefault(loc.parent_id, []).append(loc)
    return jsonify([location_tree(r, children) for r in children.get(None, [])])


@bp.post("/locations")
@login_required
def create_location():
    data = json_body()
    parent_id, error = _validate_parent(data.get("parentId"))
    if error:
        return jsonify({"error": error}), 422
    loc = Location(
        name=clean_name(data.get("name")),
        description=data.get("description", ""),
        parent_id=parent_id,
        group_id=current_group().id,
    )
    db.session.add(loc)
    db.session.commit()
    return jsonify(location_out(loc)), 201


@bp.get("/locations/<location_id>")
@login_required
def get_location(location_id):
    return jsonify(location_out(_get(location_id)))


# Cards one location page draws for its sub-locations. Past it a group still
# gives its full count, and the page links to the sub-location for the others.
SUB_ITEM_LIMIT = 200


def _sub_locations(loc) -> list:
    """(location id, name, path below ``loc``) for every location under it, in
    path order. One query for the household, then a walk in Python."""
    children = {}
    for lid, name, parent_id in (db.session.query(Location.id, Location.name, Location.parent_id)
                                 .filter_by(group_id=loc.group_id)):
        children.setdefault(parent_id, []).append((lid, name))
    out, seen = [], {loc.id}
    stack = [(loc.id, "")]
    while stack:
        parent_id, above = stack.pop()
        for lid, name in children.get(parent_id, []):
            if lid not in seen:
                seen.add(lid)
                path = f"{above} › {name}" if above else name
                out.append((lid, name, path))
                stack.append((lid, path))
    return sorted(out, key=lambda row: (row[2].lower(), row[0]))


@bp.get("/locations/<location_id>/below")
@login_required
def location_below(location_id):
    """What the locations under this one hold, grouped by sub-location, and what
    a delete of this location reaches. Apart from GET /locations/<id>, whose
    items and totals stay those of the location itself.

    Only readable items are listed or counted, and a sub-location without any is
    left out, so a hidden item never shows as a gap or in a count."""
    loc = _get(location_id)
    subs = _sub_locations(loc)
    everywhere = [loc.id] + [lid for lid, _name, _path in subs]
    bin_ids = [b for (b,) in db.session.query(Bin.id).filter(Bin.location_id.in_(everywhere))]
    # Light rows first: the counts need every placement, the cards only some.
    placed = (vault.visible(
        db.session.query(ItemHolding.id, ItemHolding.item_id, ItemHolding.location_id)
        .join(Item, Item.id == ItemHolding.item_id))
        .filter(db.or_(ItemHolding.location_id.in_(everywhere), ItemHolding.bin_id.in_(bin_ids)))
        .order_by(func.lower(Item.name), ItemHolding.id).all())
    by_location = {}
    for holding_id, _item_id, at in placed:
        by_location.setdefault(at, []).append(holding_id)

    shown, room = {}, SUB_ITEM_LIMIT
    for lid, _name, _path in subs:
        shown[lid] = by_location.get(lid, [])[:room]
        room -= len(shown[lid])
    wanted = [h for ids in shown.values() for h in ids]
    # Everything item_summary touches, as in GET /items.
    item = selectinload(ItemHolding.item)
    holdings = {h.id: h for h in db.session.query(ItemHolding)
                .filter(ItemHolding.id.in_(wanted))
                .options(item.selectinload(Item.attachments),
                         item.selectinload(Item.holdings),
                         item.selectinload(Item.labels),
                         item.selectinload(Item.location),
                         item.selectinload(Item.bin).selectinload(Bin.location),
                         item.selectinload(Item.bin).selectinload(Bin.attachments))}
    groups = [
        {"id": lid, "name": name, "path": path, "itemCount": len(by_location[lid]),
         "items": [item_summary(holdings[h].item) | {"quantityHere": num(holdings[h].quantity)}
                   for h in shown[lid]]}
        for lid, name, path in subs if by_location.get(lid)
    ]
    return jsonify({
        "itemCount": sum(g["itemCount"] for g in groups),
        "groups": groups,
        "onDelete": {"items": len({item_id for _h, item_id, _at in placed}),
                     "bins": len(bin_ids), "locations": len(subs)},
    })


@bp.put("/locations/<location_id>")
@login_required
def update_location(location_id):
    loc = _get(location_id)
    data = json_body()
    if "name" in data:
        loc.name = clean_name(data["name"])
    if "description" in data:
        loc.description = data["description"]
    if "parentId" in data:
        parent_id, error = _validate_parent(data["parentId"], moving=loc)
        if error:
            return jsonify({"error": error}), 422
        loc.parent_id = parent_id
    db.session.commit()
    return jsonify(location_out(loc))


@bp.get("/locations/<location_id>/path")
@login_required
def location_path(location_id):
    """Full ancestor chain (root → this location) for breadcrumbs."""
    loc = _get(location_id)
    chain, node, seen = [], loc, set()
    while node is not None and node.id not in seen:
        seen.add(node.id)
        chain.append({"id": node.id, "name": node.name})
        node = node.parent
    return jsonify(list(reversed(chain)))


def _note_where_hidden_items_were(loc) -> None:
    """A placement goes with its location. A locked session deleting one was never told
    of a hidden item's, and it can't be asked, so the item keeps where it was in its notes,
    for whoever unlocks."""
    for child in loc.children:
        _note_where_hidden_items_were(child)
    for h in {*loc.holdings, *(h for b in loc.bins for h in b.holdings)}:
        if h.item and not vault.readable(h.item):
            place = location_path_str(loc) + (f" › {h.bin.name}" if h.bin else "")
            h.item.notes = f"{h.item.notes}\nWas in {place} until that was deleted.".strip()


@bp.delete("/locations/<location_id>")
@login_required
def delete_location(location_id):
    loc = _get(location_id)
    _note_where_hidden_items_were(loc)
    db.session.delete(loc)
    db.session.commit()
    return "", 204
