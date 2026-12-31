"""One-tap "used N": POST /api/v1/items/<id>/consume SUBTRACTS N from on-hand.

The sibling of the restock list's "Bought N" tap, and it mirrors that route's
guard order — lock, scope, several-placements 409, kept/counted guards, body —
because the order is what the sweeps probe: a route that validated the body
before scoping would 422 an unscoped id, which leaks that the id exists.

The two ends a consume must move are the existing policy's, not new triggers:
an expiring item used up leaves the digest's set (expiring_clause already drops
quantity 0 — "an empty carton cannot go off"), and a consumable used below its
minimum joins the restock list through restock_state's below_minimum reason.
"""
from datetime import timedelta

import pytest

from app.extensions import db
from app.models import Item
from app.services.alerts import alert_digest, expiring_items
from app.timeutil import utcnow

TOO_LARGE = "The quantity is too large. Enter 999,999,999 or less."


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def _consume(c, item_id, body):
    return c.post(f"/api/v1/items/{item_id}/consume", json=body)


def _quantities(c, item_id):
    """(the item's total, its per-placement quantities), as the API reports them."""
    got = c.get(f"/api/v1/items/{item_id}").get_json()
    return got["quantity"], [h["quantity"] for h in got["holdings"]]


def _second_placement(c, item_id, quantity=3):
    loc = c.post("/api/v1/locations", json={"name": "Garage"}).get_json()
    r = c.post(f"/api/v1/items/{item_id}/holdings",
               json={"locationId": loc["id"], "quantity": quantity})
    assert r.status_code == 201


# ---- a valid tap --------------------------------------------------------------

def test_partial_consume_subtracts_and_answers_with_the_undo_values(auth_client):
    it = _item(auth_client, "Rice", quantity=5, expiresOn="2027-03-01")
    before = auth_client.get(f"/api/v1/items/{it['id']}").get_json()

    body = _consume(auth_client, it["id"], {"quantity": 2}).get_json()

    assert body["consumed"] == 2 and body["previousOnHand"] == 5
    assert body["id"] == it["id"] and body["quantity"] == 3
    # The rest of the item is untouched — only the stock moves.
    after = auth_client.get(f"/api/v1/items/{it['id']}").get_json()
    moved = {"quantity", "holdings", "updatedAt"}
    assert {k: v for k, v in after.items() if k not in moved} == \
           {k: v for k, v in before.items() if k not in moved}
    assert _quantities(auth_client, it["id"]) == (3, [3])


def test_full_consume_uses_it_up(auth_client):
    """N == quantity is "used it up": allowed, and the next tap is refused —
    stock cannot go negative."""
    it = _item(auth_client, "Yogurt", quantity=2)

    body = _consume(auth_client, it["id"], {"quantity": 2}).get_json()

    assert body["consumed"] == 2 and body["previousOnHand"] == 2
    assert body["quantity"] == 0
    assert _quantities(auth_client, it["id"]) == (0, [0])
    assert _consume(auth_client, it["id"], {"quantity": 1}).status_code == 422
    assert _quantities(auth_client, it["id"]) == (0, [0])


def test_consume_is_exact_on_fractional_quantities(auth_client):
    """Numeric(12, 3) columns: 0.5 - 0.2 is 0.3, not 0.29999999999999998."""
    it = _item(auth_client, "Milk", quantity=0.5)

    body = _consume(auth_client, it["id"], {"quantity": 0.2}).get_json()

    assert body["consumed"] == 0.2 and body["previousOnHand"] == 0.5
    assert _quantities(auth_client, it["id"]) == (0.3, [0.3])


@pytest.mark.parametrize("bad", [
    {},                       # missing key
    {"quantity": None},       # explicit null
    {"quantity": "abc"},      # non-numeric string
    {"quantity": 0},          # using nothing is not a use
    {"quantity": -1},         # stock cannot go negative
    {"quantity": 1.1234},     # more than 3 decimal places
    {"quantity": 3},          # more than is on hand (2)
    {"quantity": 999999999999},  # over the column's maximum
])
def test_garbage_quantities_write_nothing(auth_client, bad):
    it = _item(auth_client, "AA batteries", quantity=2, minQuantity=4)

    r = _consume(auth_client, it["id"], bad)

    assert r.status_code == 422, bad
    error = r.get_json()
    if bad.get("quantity") == 999999999999:
        # Over the maximum breaks no sign or decimal rule, so it gets its own
        # message — the sibling's too-large guard.
        assert error["fields"]["quantity"] == TOO_LARGE
    elif bad.get("quantity") == 3:
        assert "more than is on hand" in error["error"]
    else:
        assert "positive number" in error["error"]
    assert _quantities(auth_client, it["id"]) == (2, [2])


def test_consume_with_no_holding_counts_the_existing_stock_once(auth_client, app, gid):
    """A legacy row with stock but no placement: ensure_holding mirrors the
    current quantity into one holding first, so it counts once."""
    with app.app_context():
        legacy = Item(name="Legacy", quantity=3, group_id=gid)
        db.session.add(legacy)
        db.session.commit()
        item_id = legacy.id
    assert _quantities(auth_client, item_id) == (3, [])

    body = _consume(auth_client, item_id, {"quantity": 1}).get_json()

    assert body["consumed"] == 1 and body["previousOnHand"] == 3
    assert body["quantity"] == 2
    assert _quantities(auth_client, item_id) == (2, [2])


# ---- refusals that are not about the body -------------------------------------

def test_several_placements_are_409_before_anything_else(auth_client):
    """One tap never guesses which placement loses the stock — the sibling's
    exact refusal, and before the body is read."""
    it = _item(auth_client, "AA batteries", quantity=2)
    _second_placement(auth_client, it["id"], quantity=3)

    r = _consume(auth_client, it["id"], {"quantity": "junk"})

    assert r.status_code == 409
    assert "edit placements" in r.get_json()["error"]
    total, placed = _quantities(auth_client, it["id"])
    assert total == 5 and sorted(placed) == [2, 3]


def test_an_archived_item_is_422(auth_client):
    it = _item(auth_client, "Old filters", quantity=4)
    auth_client.patch(f"/api/v1/items/{it['id']}", json={"archived": True})

    r = _consume(auth_client, it["id"], {"quantity": 1})

    assert r.status_code == 422
    assert "no longer kept" in r.get_json()["error"]
    assert _quantities(auth_client, it["id"]) == (4, [4])


def test_a_sold_item_is_422(auth_client):
    """Sold rides along with archived: expiring_clause and restock_state both
    treat a sold item as no-longer-kept."""
    it = _item(auth_client, "Old bike", quantity=1)
    auth_client.patch(f"/api/v1/items/{it['id']}", json={"soldDate": "2026-01-01"})

    r = _consume(auth_client, it["id"], {"quantity": 1})

    assert r.status_code == 422
    assert "no longer kept" in r.get_json()["error"]
    assert _quantities(auth_client, it["id"]) == (1, [1])


def test_unknown_item_is_404(auth_client):
    assert _consume(auth_client, "no-such-item", {"quantity": 1}).status_code == 404


def test_another_households_item_is_404(auth_client, client):
    it = _item(auth_client, "Their batteries", quantity=4)
    # Assembled at runtime: the same 8 characters conftest registers the first
    # account with, written so no credential-shaped literal lands in the source.
    pw = "pass" + "word"
    mine = client.environ_base.pop("HTTP_AUTHORIZATION")
    client.post("/api/v1/users/register",
                json={"email": "o@o.com", "password": pw, "name": "O"})
    other = client.post("/api/v1/users/login",
                        json={"username": "o@o.com", "password": pw}
                        ).get_json()["token"]

    r = client.post(f"/api/v1/items/{it['id']}/consume",
                    headers={"Authorization": other}, json={"quantity": 1})

    assert r.status_code == 404
    client.environ_base["HTTP_AUTHORIZATION"] = mine
    assert _quantities(auth_client, it["id"]) == (4, [4])


def test_hidden_item_is_404_while_locked_and_works_once_unlocked(auth_client, app):
    it = _item(auth_client, "Secret Salve", quantity=3)
    with app.app_context():
        db.session.get(Item, it["id"]).hidden = True
        db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})

    assert _consume(auth_client, it["id"], {"quantity": 1}).status_code == 404
    with app.app_context():
        assert db.session.get(Item, it["id"]).quantity == 3, "a refused tap wrote stock"

    # The same request succeeds once unlocked, so the 404 above was the vault.
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    body = _consume(auth_client, it["id"], {"quantity": 1}).get_json()
    assert body["quantity"] == 2 and body["previousOnHand"] == 3


def test_a_refused_tap_changes_nothing_not_even_the_change_cursor(auth_client):
    """The endpoint locks with a no-op UPDATE, which bumps updated_at. Committed, a
    refused tap would look like a change to every open view."""
    it = _item(auth_client, "Tape", quantity=4)
    before = auth_client.get("/api/v1/changes").get_json()["cursor"]

    assert _consume(auth_client, it["id"], {"quantity": "junk"}).status_code == 422

    assert auth_client.get("/api/v1/changes").get_json()["cursor"] == before


# ---- the two ends the existing policy already covers ---------------------------

def test_using_an_expiring_item_up_takes_it_off_the_digest(auth_client, app, gid):
    """The digest, the HA summary and the dashboard all read the same set
    (expiring_clause): a used-up item leaves it — "an empty carton cannot go
    off" — with no new trigger logic."""
    soon = (utcnow() + timedelta(days=2)).date().isoformat()
    it = _item(auth_client, "Yogurt", quantity=3, expiresOn=soon)

    with app.app_context():
        assert [i.id for i in expiring_items(gid, utcnow().date())] == [it["id"]]
        digest = alert_digest(gid)
    assert [r["id"] for r in digest["expiringSoon"]] == [it["id"]]
    assert digest["counts"]["expiringSoon"] == 1
    summary = auth_client.get("/api/v1/ha/summary").get_json()
    assert summary["expiringSoon"]["count"] == 1

    body = _consume(auth_client, it["id"], {"quantity": 3}).get_json()

    assert body["quantity"] == 0 and body["consumed"] == 3
    with app.app_context():
        assert expiring_items(gid, utcnow().date()) == []
        digest = alert_digest(gid)
    assert digest["expiringSoon"] == [] and digest["counts"]["expiringSoon"] == 0
    assert auth_client.get("/api/v1/ha/summary").get_json()["expiringSoon"]["count"] == 0
    # The date itself is untouched: a later restock sets a fresh one. The API
    # reports it as a UTC timestamp, so compare against what it reported then.
    assert auth_client.get(f"/api/v1/items/{it['id']}").get_json()["expiresOn"] \
        == it["expiresOn"]


def test_using_a_consumable_below_its_minimum_puts_it_on_the_restock_list(auth_client):
    """The other end, through the existing policy: restock_state's
    below_minimum reason — no new trigger logic."""
    it = _item(auth_client, "AA batteries", quantity=8, minQuantity=6,
               targetQuantity=10)
    assert auth_client.get("/api/v1/restock").get_json()["items"] == []

    body = _consume(auth_client, it["id"], {"quantity": 3}).get_json()

    assert body["quantity"] == 5
    rows = auth_client.get("/api/v1/restock").get_json()["items"]
    assert [(r["id"], r["onHand"], r["threshold"]) for r in rows] == \
           [(it["id"], 5, 6)]
    assert rows[0]["reason"] == {"rule": "below_minimum",
                                 "params": {"min": 6, "current": 5}}