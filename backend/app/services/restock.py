"""Policy-driven restock suggestions — which consumables are running low.

Mirrors Edibl's reorder service (the reference implementation, per the SOP's
reference-then-mirror rule), simplified to HomeHoard's model: no reservations,
no lot kinds — an item's quantity is already the sum of its holdings.

One source of truth for "is this low", shared by GET /restock, the HA summary
(so an automation or to-do card can act on it) and the notifier digest. An item
with no min_quantity has no policy and is never suggested: most inventory is
not a consumable, and nagging about a couch would teach people to ignore the
list.
"""
import json
from datetime import datetime, timezone

from sqlalchemy import func

from ..extensions import db
from ..models import AppSetting, Item, ItemHolding
from . import vault


def restock_state(item) -> dict | None:
    """The one low-stock computation. None when the item has no policy."""
    if item.min_quantity is None:
        return None
    from ..schemas.serializers import num  # local: schemas imports services
    on_hand = item.quantity or 0
    threshold = item.min_quantity
    target = item.target_quantity if item.target_quantity is not None else threshold
    # Buying the suggestion must take the item off the list, and at the threshold
    # still counts as low: so up to the target, or one past the threshold when the
    # target doesn't reach beyond it. Never a nonsensical zero/negative ask.
    goal = target if target > threshold else threshold + 1
    need = round(max(goal - on_hand, 1), 4)
    return {
        "id": item.id,
        "name": item.name,
        "onHand": num(on_hand),
        "threshold": num(threshold),
        "target": num(target),
        "suggestedQuantity": num(need),
        # Sold or archived: the household no longer keeps it, so nothing is low.
        "isLow": on_hand <= threshold and not item.archived and item.sold_date is None,
    }


def restock_suggestions(gid, *, include_hidden=None) -> list[dict]:
    """Everything at/below its threshold, lowest first.

    Vault-aware via the standard query filter: an unlocked session sees its
    hidden consumables' needs, a locked one does not. The notifier digest must
    NOT pass include_hidden — it uses `never_hidden` semantics by calling this
    with the default in a request-less context, where visible() excludes.
    """
    q = vault.visible(
        db.session.query(Item).filter(
            Item.group_id == gid,
            Item.min_quantity.isnot(None),
            Item.archived.is_(False),
        ),
        include_hidden=include_hidden,
    )
    out = []
    for item in q.all():
        st = restock_state(item)
        if st is None or not st["isLow"]:
            continue
        st.pop("isLow")
        out.append(st)
    out.sort(key=lambda s: (s["onHand"], s["name"].lower()))
    return out


# ---- shopping-list check state -----------------------------------------------
#
# One AppSetting row holds the whole map as JSON: {item_id: ISO-8601 UTC}. NOT
# via services/settings_store — its allowlist would silently drop this key —
# and no new table: the generic key/value row is exactly what it is for.
_TICKS_ROW = "restock_shopping_checked"


def shopping_checked() -> dict:
    """The persisted check-off map, {item_id: timestamp}. A missing row or a
    malformed value reads as nothing checked."""
    row = db.session.get(AppSetting, _TICKS_ROW)
    if row is None or not row.value:
        return {}
    try:
        data = json.loads(row.value)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def set_shopping_checked(item_id: str, checked: bool) -> str | None:
    """Tick (checked -> now) or untick (False -> remove) one item's entry and
    commit; returns the stored timestamp, or None when unticked. Entries for
    items that are no longer low are never pruned: list rows always come from
    the live suggestions, so a stale entry is invisible."""
    stamp = datetime.now(timezone.utc).isoformat() if checked else None
    current = shopping_checked()
    if stamp is None:
        if item_id not in current:
            return None
        current.pop(item_id)
    else:
        current[item_id] = stamp
    row = db.session.get(AppSetting, _TICKS_ROW)
    if row is None:
        db.session.add(AppSetting(key=_TICKS_ROW, value=json.dumps(current)))
    else:
        row.value = json.dumps(current)
    db.session.commit()
    return stamp


def in_several_places(item_ids) -> set:
    """Which of these items have more than one placement. A one-tap restock has
    no way to say which placement the purchase went into, so it refuses them."""
    rows = (db.session.query(ItemHolding.item_id)
            .filter(ItemHolding.item_id.in_(item_ids))
            .group_by(ItemHolding.item_id)
            .having(func.count() > 1))
    return {item_id for (item_id,) in rows}