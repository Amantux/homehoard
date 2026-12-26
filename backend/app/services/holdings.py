"""Keep an item's denormalized total quantity + primary placement in sync with
its holdings (the source of truth for per-placement quantities).

`ItemHolding` rows are authoritative. `Item.quantity` is their sum and
`Item.location_id`/`bin_id` mirror the *primary* (largest) holding — kept in sync
so every existing single-placement read (serializers, statistics, the location
tree, MCP, frontend) keeps working unchanged.
"""
from sqlalchemy import select, update

from ..extensions import db
from ..models import Item, ItemHolding


def lock_item(item) -> None:
    """Serialise read-modify-write on one item (its holdings, quantity, checkout).

    Call it after the request has found the item and before it reads any value it
    will act on. A no-op UPDATE takes the lock on both backends: the row on
    Postgres, the database's write lock on SQLite (where with_for_update does
    nothing); it is held to commit/rollback. Everything already loaded is then
    expired, so the next read sees what a request that held the lock before us
    committed — the same approach as the restock route."""
    db.session.execute(
        update(Item).where(Item.id == item.id).values(group_id=Item.group_id)
        .execution_options(synchronize_session=False))
    db.session.expire_all()


def lock_items(item_ids) -> None:
    """lock_item for many items in one query, for a bulk write whose transaction
    has already written something: on SQLite, which ignores FOR UPDATE, that
    earlier write is what holds the lock. Ordered, so two callers can't deadlock."""
    db.session.execute(select(Item.id).where(Item.id.in_(item_ids))
                       .order_by(Item.id).with_for_update())
    db.session.expire_all()


def resync_item(item) -> None:
    """Recompute item.quantity (sum) + primary location/bin from its holdings.
    Call after any holding add/edit/move/delete."""
    holdings = list(item.holdings)
    if not holdings:
        item.quantity = 0
    else:
        item.quantity = round(sum(h.quantity or 0 for h in holdings), 4)
        primary = primary_holding(item)
        item.location_id = primary.location_id
        item.bin_id = primary.bin_id
    _end_restock_snooze_when_not_low(item)


def _end_restock_snooze_when_not_low(item) -> None:
    """A low-stock snooze belongs to the round it was set for. Once the item is
    off the restock list (refilled through the form or a placement, its minimum
    lowered, sold or archived) that round is over, so the snooze ends here —
    every stock write recomputes through resync_item — and the next time it
    runs low the digest and Home Assistant say so. A stale snooze must never
    mask the next round."""
    if item.snoozed_until is None:
        return
    from .restock import restock_state  # local: restock is the one "is low" policy
    state = restock_state(item)
    if state is None or not state["isLow"]:
        item.snoozed_until = None


def ensure_holding(item) -> None:
    """Give an item its initial holding, mirroring its current placement, if it
    has none. Used on item create and by the migration backfill."""
    if item.holdings:
        return
    # Append to the relationship only (don't also set item_id / db.session.add,
    # which can double-insert into the collection). Cascade persists it.
    item.holdings.append(ItemHolding(
        location_id=item.location_id,
        bin_id=item.bin_id,
        quantity=item.quantity if item.quantity is not None else 1,
        group_id=item.group_id,
    ))


def primary_holding(item):
    """The holding whose bin/location the item mirrors: the largest. On a tie, one
    with a place wins over one with none (else a merged item can show no location
    while half of it is on a shelf), then the id, so it's deterministic."""
    if not item.holdings:
        return None
    return min(item.holdings, key=lambda h: (
        -(h.quantity or 0), h.location_id is None and h.bin_id is None, h.id or ""))


def resync_bin_holdings(bin_) -> None:
    """A bin moved (its location changed) or is being detached: reflect it into
    every holding in the bin, then resync each affected item's primary/total."""
    affected = {h.item for h in bin_.holdings if h.item}
    for h in list(bin_.holdings):
        h.location_id = bin_.location_id
    for it in affected:
        resync_item(it)
