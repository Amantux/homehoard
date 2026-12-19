"""The check-off shopping list: the restock rows plus a persisted tick per item.

The ticks live in ONE AppSetting row (key ``restock_shopping_checked``, a JSON
map — no new table), and the rows come from the same restock_suggestions call
GET /restock makes, so the shopping list can never disagree with the restock
list. A purchase (POST /restock/<id>/restocked) clears the item's tick; Undo of
the purchase does not restore it.
"""
import json

import pytest

from app.extensions import db
from app.models import AppSetting, Item

H = "/api/v1"


def _item(c, name, **kw):
    return c.post(f"{H}/items", json={"name": name, **kw}).get_json()


def _hide(app, item_id):
    with app.app_context():
        db.session.get(Item, item_id).hidden = True
        db.session.commit()


def _list(c):
    return c.get(f"{H}/restock/shopping-list")


def _check(c, item_id, checked):
    return c.post(f"{H}/restock/shopping-list/check",
                  json={"item_id": item_id, "checked": checked})


def _ticks(app):
    """The persisted map, straight from the AppSetting row."""
    with app.app_context():
        row = db.session.get(AppSetting, "restock_shopping_checked")
        return json.loads(row.value) if row and row.value else {}


# ---- the list -----------------------------------------------------------------

def test_shopping_list_mirrors_restock_rows_with_checked_null(auth_client):
    _item(auth_client, "AA batteries", quantity=2, minQuantity=4, targetQuantity=12)
    _item(auth_client, "Tape", quantity=4, minQuantity=4)
    _item(auth_client, "Couch", quantity=1)   # no policy — never suggested

    restock = auth_client.get(f"{H}/restock").get_json()["items"]
    r = _list(auth_client)
    body = r.get_json()

    assert r.status_code == 200
    assert body["total"] == len(restock)
    # Same rows, same order, same fields — plus the tick state.
    assert [{k: v for k, v in row.items() if k != "checked"}
            for row in body["items"]] == restock
    assert all(row["checked"] is None for row in body["items"])


def test_hidden_archived_and_no_policy_items_never_appear(auth_client, app):
    """Mirrors the restock list's exclusions: the vault, the archive and the
    policy-less all stay off the shopping list too."""
    low = _item(auth_client, "Secret pills", quantity=0, minQuantity=2)
    _hide(app, low["id"])
    archived = _item(auth_client, "Old filters", quantity=0, minQuantity=2)
    auth_client.patch(f"{H}/items/{archived['id']}", json={"archived": True})
    _item(auth_client, "Couch", quantity=1)   # no policy

    assert _list(auth_client).get_json()["items"] == []


def test_a_malformed_or_missing_row_reads_as_nothing_checked(auth_client, app):
    it = _item(auth_client, "Bags", quantity=1, minQuantity=4)
    with app.app_context():
        db.session.add(AppSetting(key="restock_shopping_checked", value="{not json"))
        db.session.commit()

    rows = _list(auth_client).get_json()["items"]
    assert rows[0]["checked"] is None

    # And a fresh tick overwrites the corrupt value instead of dying on it.
    assert _check(auth_client, it["id"], True).status_code == 200
    assert set(_ticks(app)) == {it["id"]}


# ---- the tick -----------------------------------------------------------------

def test_check_is_persisted_server_side_and_uncheck_clears_it(app, auth_client):
    it = _item(auth_client, "AA batteries", quantity=2, minQuantity=4)

    r = _check(auth_client, it["id"], True)

    assert r.status_code == 200
    stamp = r.get_json()["checked"]
    assert stamp and _ticks(app) == {it["id"]: stamp}

    # A brand-new client (fresh session) still sees the tick: it is the server's.
    fresh = app.test_client()
    fresh.environ_base["HTTP_AUTHORIZATION"] = auth_client.environ_base["HTTP_AUTHORIZATION"]
    assert [row["checked"] for row in _list(fresh).get_json()["items"]] == [stamp]

    assert _check(fresh, it["id"], False).get_json()["checked"] is None
    assert _list(fresh).get_json()["items"][0]["checked"] is None
    assert _ticks(app) == {}


def test_purchase_clears_the_check_and_drops_the_row(auth_client, app):
    it = _item(auth_client, "AA batteries", quantity=2, minQuantity=4, targetQuantity=12)
    assert _check(auth_client, it["id"], True).get_json()["checked"]

    r = auth_client.post(f"{H}/restock/{it['id']}/restocked")

    assert r.status_code == 200
    assert _list(auth_client).get_json()["items"] == []   # no longer low
    assert _ticks(app) == {}


def test_undo_of_a_purchase_does_not_restore_the_cleared_check(auth_client):
    it = _item(auth_client, "Bags", quantity=1, minQuantity=6, targetQuantity=9)
    _check(auth_client, it["id"], True)

    body = auth_client.post(f"{H}/restock/{it['id']}/restocked").get_json()
    auth_client.put(f"{H}/items/{it['id']}", json={"quantity": body["previousOnHand"]})

    # Low again, so back on the list — with no tick.
    assert [(row["id"], row["checked"])
            for row in _list(auth_client).get_json()["items"]] == [(it["id"], None)]


# ---- refusals -----------------------------------------------------------------

def test_shopping_list_requires_auth(client):
    assert client.get(f"{H}/restock/shopping-list").status_code == 401
    assert client.post(f"{H}/restock/shopping-list/check",
                       json={"item_id": "x", "checked": True}).status_code == 401


def test_read_only_key_may_list_but_not_check(client):
    client.post(f"{H}/users/register",
                json={"email": "ro@x.com", "password": "pw123456", "name": "R"})
    jwt = client.post(f"{H}/users/login",
                      json={"username": "ro@x.com", "password": "pw123456"}
                      ).get_json()["token"]
    r = client.post(f"{H}/tokens", headers={"Authorization": jwt},
                    json={"name": "ro", "scope": "rest", "access": "read"})
    read = f"Bearer {r.get_json()['token']}"

    assert client.get(f"{H}/restock/shopping-list",
                      headers={"Authorization": read}).status_code == 200
    blocked = client.post(f"{H}/restock/shopping-list/check",
                          headers={"Authorization": read},
                          json={"item_id": "x", "checked": True})
    assert blocked.status_code == 403   # the central read-only gate
    assert blocked.get_json()["error"] == "this API key is read-only"


def test_check_unknown_item_is_404(auth_client):
    assert _check(auth_client, "no-such-item", True).status_code == 404


def test_check_hidden_item_is_404_while_locked(auth_client, app):
    """The vault case: a hidden item is indistinguishable from an absent one,
    so the tick endpoint can never confirm it exists."""
    it = _item(auth_client, "Secret consumable", quantity=0, minQuantity=2)
    _hide(app, it["id"])

    assert _check(auth_client, it["id"], True).status_code == 404
    assert _ticks(app) == {}


def test_check_another_households_item_is_404(auth_client, client, app):
    it = _item(auth_client, "Their batteries", quantity=1, minQuantity=4)
    mine = client.environ_base.pop("HTTP_AUTHORIZATION")
    client.post(f"{H}/users/register",
                json={"email": "o@o.com", "password": "password", "name": "O"})
    other = client.post(f"{H}/users/login",
                        json={"username": "o@o.com", "password": "password"}
                        ).get_json()["token"]

    r = client.post(f"{H}/restock/shopping-list/check",
                    json={"item_id": it["id"], "checked": True},
                    headers={"Authorization": other})

    assert r.status_code == 404
    assert _ticks(app) == {}
    client.environ_base["HTTP_AUTHORIZATION"] = mine


@pytest.mark.parametrize("checked", [True, False])
def test_check_item_that_is_not_on_the_list_is_422(auth_client, checked):
    """Archived, no longer low, or no policy: the same refusals as
    POST /restock/<id>/restocked, so the endpoint confirms nothing the list
    cannot show."""
    archived = _item(auth_client, "Old filters", quantity=1, minQuantity=4)
    auth_client.patch(f"{H}/items/{archived['id']}", json={"archived": True})
    restocked = _item(auth_client, "Tape", quantity=10, minQuantity=4)
    no_policy = _item(auth_client, "Couch", quantity=1)

    for it in (archived, restocked, no_policy):
        r = _check(auth_client, it["id"], checked)
        assert r.status_code == 422, (it["name"], checked)


def test_check_non_object_body_is_422(auth_client):
    r = auth_client.post(f"{H}/restock/shopping-list/check", json=[])

    assert r.status_code == 422
    assert r.get_json()["fields"] == {"body": "must be a JSON object"}