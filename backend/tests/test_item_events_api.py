"""The item's history, as the item-detail endpoint reads it.

GET /items/<id>/events is the item-detail answer for the log: the same _get
means the same refusals — an unknown id, another group's item, a trashed item
and a hidden item while the vault is locked are all the 404 the item itself
answers with, so the history is no more readable than the item it belongs to.
The events come back newest first, and a read-only key reads them like any
other GET, since read-only is enforced centrally for safe methods.
"""
from app.extensions import db
from app.models import Item
# The IDOR sweep's register-and-log-in helper: the second household's credential
# lives there, not here (test_locations_below.py sets the precedent for
# importing a helper from a sibling test module).
from test_idor_sweep import _tok

H = "/api/v1"


def _item(c, name="Desk Lamp"):
    r = c.post(f"{H}/items", json={"name": name})
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()


def _events(c, item_id):
    return c.get(f"{H}/items/{item_id}/events")


def test_events_come_back_newest_first(app, auth_client):
    # A new item starts at quantity 1 (Item.quantity defaults to 1), so the
    # purchase of 2 below runs 1 -> 3.
    item = _item(auth_client)
    auth_client.put(f"{H}/items/{item['id']}", json={"name": "Desk Lamp II"})
    auth_client.put(f"{H}/items/{item['id']}", json={"description": "by the window"})
    r = auth_client.post(f"{H}/items/{item['id']}/purchase", json={"quantity": 2})
    assert r.status_code == 200, r.get_data(as_text=True)

    r = _events(auth_client, item["id"])
    assert r.status_code == 200
    events = r.get_json()
    assert isinstance(events, list)
    # Newest first: the purchase, then the description edit, then the rename.
    assert [e["field"] for e in events] == ["quantity", "description", "name"]
    newest, mid, oldest = events
    assert set(newest) == {"id", "kind", "field", "oldValue", "newValue",
                           "actor", "createdAt"}
    assert (newest["kind"], newest["oldValue"], newest["newValue"]) == (
        "purchase", "1", "3")
    assert (mid["kind"], mid["field"], mid["oldValue"], mid["newValue"]) == (
        "edit", "description", "", "by the window")
    assert (oldest["kind"], oldest["field"], oldest["oldValue"],
            oldest["newValue"]) == ("edit", "name", "Desk Lamp", "Desk Lamp II")
    assert all(e["actor"] == "T" for e in events)
    assert all(e["createdAt"].endswith("+00:00") for e in events)


def test_an_unknown_id_is_404(app, auth_client):
    assert _events(auth_client, "no-such-item").status_code == 404


def test_another_groups_item_is_refused_like_the_item_itself(app, auth_client):
    item = _item(auth_client)
    auth_client.put(f"{H}/items/{item['id']}", json={"name": "Desk Lamp II"})
    c2 = app.test_client()
    c2.environ_base["HTTP_AUTHORIZATION"] = _tok(c2, "b@x.com")

    # The item-detail answer for a foreign id, to the letter: the same 404, and
    # the same body as an id that never existed — a foreign id must not be
    # tellable apart from an absent one.
    detail = c2.get(f"{H}/items/{item['id']}")
    events = _events(c2, item["id"])
    absent = _events(c2, "no-such-item")
    assert detail.status_code == events.status_code == absent.status_code == 404
    assert events.get_json() == detail.get_json() == absent.get_json()


def test_a_trashed_items_history_leaves_with_it(app, auth_client):
    item = _item(auth_client)
    auth_client.put(f"{H}/items/{item['id']}", json={"name": "Desk Lamp II"})
    assert len(_events(auth_client, item["id"]).get_json()) == 1

    assert auth_client.delete(f"{H}/items/{item['id']}").status_code == 204
    # Gone with the item, as the item itself is: 404, not an empty log that
    # would prove the item exists.
    assert _events(auth_client, item["id"]).status_code == 404


def test_a_hidden_items_history_is_gone_while_the_vault_is_locked(app, auth_client):
    item = _item(auth_client, "Secret Lamp")
    auth_client.put(f"{H}/items/{item['id']}", json={"name": "Secret Lamp II"})
    with app.app_context():
        db.session.get(Item, item["id"]).hidden = True
        db.session.commit()

    # While locked, the history answers exactly as the item does — the same 404,
    # the same body, down to an absent item's.
    detail = auth_client.get(f"{H}/items/{item['id']}")
    events = _events(auth_client, item["id"])
    assert detail.status_code == events.status_code == 404
    assert events.get_json() == detail.get_json()

    # ... and comes back the way the item does: unlock the vault.
    assert auth_client.post(f"{H}/vault/passphrase",
                            json={"phrase": "open sesame"}).status_code == 200
    assert auth_client.post(f"{H}/vault/unlock",
                            json={"phrase": "open sesame"}).status_code == 200
    r = _events(auth_client, item["id"])
    assert r.status_code == 200
    assert [e["newValue"] for e in r.get_json()] == ["Secret Lamp II"]


def test_a_read_only_key_can_read_the_history(app, auth_client):
    item = _item(auth_client)
    auth_client.put(f"{H}/items/{item['id']}", json={"name": "Desk Lamp II"})
    token = auth_client.post(
        f"{H}/tokens", json={"name": "ro", "access": "read"}).get_json()["token"]
    c = app.test_client()
    c.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {token}"

    r = _events(c, item["id"])
    assert r.status_code == 200
    assert [e["field"] for e in r.get_json()] == ["name"]


def test_an_unknown_caller_is_refused(app, auth_client):
    item = _item(auth_client)
    assert app.test_client().get(
        f"{H}/items/{item['id']}/events").status_code == 401