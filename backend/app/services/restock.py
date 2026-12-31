"""Policy-driven restock suggestions — which consumables are running low.

Mirrors Edibl's reorder service (the reference implementation, per the SOP's
reference-then-mirror rule), simplified to HomeHoard's model: no reservations,
no lot kinds — an item's quantity is already the sum of its holdings.

One source of truth for "is this low", shared by GET /restock, the HA summary
(so an automation or to-do card can act on it) and the notifier digest. An item
with no min_quantity has no policy and is never suggested BY THE LOW LOOP: most
inventory is not a consumable, and nagging about a couch would teach people to
ignore the list. The household's shopping-list queue is the exception — an item
queued to buy rides along whatever its policy, because the household said so.
"""
from sqlalchemy import func
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Bin, Item, ItemHolding, ShoppingListItem
from .alerts import EXPIRING_SOON_DAYS  # alerts imports restock only inside alert_digest: no cycle
from . import reasons, vault
from .report_dates import expiry_state, is_snoozed, today_local


def restock_state(item, now=None) -> dict | None:
    """The one low-stock computation. None when the item has no policy.

    `now` is injectable for testing; it defaults to the current instant. Also
    carries the item's expiry as an iso date plus an "expiring soon" flag on
    the digest's window, so a restock row can say how fresh the stock is."""
    if item.min_quantity is None:
        return None
    from ..schemas.serializers import iso, num  # local: schemas imports services
    on_hand = item.quantity or 0
    threshold = item.min_quantity
    target = item.target_quantity if item.target_quantity is not None else threshold
    # Buying the suggestion must take the item off the list, and at the threshold
    # still counts as low: so up to the target, or one past the threshold when the
    # target doesn't reach beyond it. Never a nonsensical zero/negative ask.
    goal = target if target > threshold else threshold + 1
    need = round(max(goal - on_hand, 1), 4)
    # The digest's own rule and window (report_dates.expiry_state against the
    # household's local today, the stored day never shifted): already expired
    # counts too — the digest lists it, so the row must flag it. And only stock
    # that is there can go off: an empty row (on hand 0) is not flagged, exactly
    # as alerts.expiring_clause leaves it out of the digest.
    expires_on = item.expires_on
    today = today_local(item.group_id, now=now)
    has_stock = item.quantity is None or item.quantity > 0
    # Sold or archived: the household no longer keeps it, so nothing is low.
    is_low = on_hand <= threshold and not item.archived and item.sold_date is None
    state = {
        "id": item.id,
        "name": item.name,
        "hidden": bool(item.hidden),  # true only for a session with the vault open
        "onHand": num(on_hand),
        "threshold": num(threshold),
        "target": num(target),
        "suggestedQuantity": num(need),
        "isLow": is_low,
        "expiresOn": expires_on.date().isoformat() if expires_on else None,
        "isExpiringSoon": has_stock and expiry_state(
            expires_on, EXPIRING_SOON_DAYS, today) is not None,
        # Reported even while the snooze is live: the purchase route validates
        # against this state, and a snoozed row the user buys from must still
        # clear. Push surfaces filter on the snooze in restock_suggestions().
        "snoozedUntil": iso(item.snoozed_until),
    }
    if is_low:
        # Explain the row with the very values that made it low. num() is
        # value-preserving, so the params equal the onHand/threshold on the row.
        state["reason"] = reasons.make_reason(
            reasons.BELOW_MINIMUM, min=num(threshold), current=num(on_hand))
    return state


def restock_suggestions(gid, *, include_hidden=None, include_snoozed=False,
                        now=None) -> list[dict]:
    """Everything at/below its threshold, lowest first — then the household's
    shopping-list queue, oldest first.

    Vault-aware via the standard query filter: an unlocked session sees its
    hidden consumables' needs, a locked one does not. The notifier digest must
    NOT pass include_hidden — it uses `never_hidden` semantics by calling this
    with the default in a request-less context, where visible() excludes.

    Snoozed consumables drop out by default: the push surfaces (digest, HA
    summary and its to-do entity) want the silence. The app's own lists
    (GET /restock, the assistant) pass ``include_snoozed=True`` so a snoozed
    row stays visible, carrying snoozedUntil, instead of vanishing. ``now`` is
    injectable for testing, like alert_digest's.

    Queued rows carry ``queued: true`` (low rows ``queued: false``) and need no
    policy: the household queuing an item IS the suggestion. An item both low
    and queued appears exactly once, as a queued row — the household put it on
    the list on purpose, and the queued section is where they will look for it.
    Queue and snooze stay independent: a snoozed queued row follows this same
    include_snoozed filtering, and queueing never lifts a snooze.
    """
    q = vault.visible(
        db.session.query(Item).filter(
            Item.group_id == gid,
            Item.min_quantity.isnot(None),
            Item.archived.is_(False),
        ),
        include_hidden=include_hidden,
    )
    from ..api.lookup import item_where  # local: api imports services
    q = q.options(selectinload(Item.location),
                  selectinload(Item.bin).selectinload(Bin.location))
    today = today_local(gid, now=now)
    out = []
    for item in q.all():
        if not include_snoozed and is_snoozed(item.snoozed_until, today):
            continue
        st = restock_state(item, now=now)
        if st is None or not st["isLow"]:
            continue
        st.pop("isLow")
        st["queued"] = False
        st["where"] = item_where(item)
        out.append(st)
    # Queued rows go last, oldest first. An item both low and queued is deduped
    # to its queued row (queued wins — see the docstring); the dedupe runs on
    # the rows that actually surface, so a snoozed queued row dropped above
    # leaves its low row to the same snooze filtering, not resurrected here.
    queued = _queued_rows(gid, today=today, include_hidden=include_hidden,
                          include_snoozed=include_snoozed, now=now)
    queued_ids = {row["id"] for row in queued}
    out = [row for row in out if row["id"] not in queued_ids]
    out.sort(key=lambda s: (s["onHand"], s["name"].lower()))
    return out + queued


def policyless_row(item, now=None) -> dict:
    """The base fields of a restock row for an item with NO min_quantity policy:
    what restock_state computes, with threshold/target/suggestedQuantity null —
    there is no policy to compute a suggestion from.

    The shopping-list queue uses it for a queued row the household added without
    a threshold, and the purchase route answers such an item's buy with it. A
    queued row is the household saying "I will buy this" — that needs no policy.
    """
    from ..schemas.serializers import iso, num  # local: schemas imports services
    on_hand = item.quantity or 0
    has_stock = item.quantity is None or item.quantity > 0
    today = today_local(item.group_id, now=now)
    expires_on = item.expires_on
    return {
        "id": item.id,
        "name": item.name,
        "hidden": bool(item.hidden),
        "onHand": num(on_hand),
        "threshold": None,
        "target": None,
        "suggestedQuantity": None,
        "expiresOn": expires_on.date().isoformat() if expires_on else None,
        "isExpiringSoon": has_stock and expiry_state(
            expires_on, EXPIRING_SOON_DAYS, today) is not None,
        "snoozedUntil": iso(item.snoozed_until),
    }


def _queued_rows(gid, *, today, include_hidden=None, include_snoozed=False,
                 now=None) -> list[dict]:
    """The household's shopping-list queue as restock rows, oldest first.

    The same exclusions as the low rows, so a queued item can never leak what
    the low loop would hide: never archived, never sold, and the vault's
    visible()/include_hidden semantics — a queued hidden item reads as absent
    while the vault is locked. A queue entry needs NO min_quantity (see
    policyless_row); one that has a policy carries its real threshold/target/
    suggestedQuantity from restock_state.
    """
    q = vault.visible(
        db.session.query(ShoppingListItem, Item)
        .join(Item, Item.id == ShoppingListItem.item_id)
        .filter(
            ShoppingListItem.group_id == gid,
            Item.archived.is_(False),
            Item.sold_date.is_(None),
        ),
        include_hidden=include_hidden,
    )
    from ..api.lookup import item_where  # local: api imports services
    from ..schemas.serializers import iso  # local: schemas imports services
    q = q.options(selectinload(Item.location),
                  selectinload(Item.bin).selectinload(Bin.location))
    out = []
    # added_at, then id: two rows queued in the same instant keep a stable
    # order (SQLite's TEXT timestamps only carry second precision).
    for entry, item in q.order_by(ShoppingListItem.added_at,
                                  ShoppingListItem.id).all():
        if not include_snoozed and is_snoozed(item.snoozed_until, today):
            continue
        st = restock_state(item, now=now)
        if st is None:
            st = policyless_row(item, now=now)
        else:
            st.pop("isLow", None)  # the feed's rows never carry the flag
        st["queued"] = True
        st["where"] = item_where(item)
        st["addedAt"] = iso(entry.added_at)
        st["note"] = entry.note
        out.append(st)
    return out


def in_several_places(item_ids) -> set:
    """Which of these items have more than one placement. A one-tap restock has
    no way to say which placement the purchase went into, so it refuses them."""
    rows = (db.session.query(ItemHolding.item_id)
            .filter(ItemHolding.item_id.in_(item_ids))
            .group_by(ItemHolding.item_id)
            .having(func.count() > 1))
    return {item_id for (item_id,) in rows}
