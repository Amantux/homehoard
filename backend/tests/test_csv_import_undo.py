"""After an import: a list of exactly what it added, and one step to undo it."""
from urllib.parse import urlencode

from app.extensions import db
from app.models import Item
from app.services import trash

API = "/api/v1"
CSV = "Name,Room\nTent,Attic\nLamp,Attic\nBoots,\n"


def _import(c, text=CSV):
    r = c.post(f"{API}/items/import", json={"data": text})
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def _names(c, **query):
    r = c.get(f"{API}/items?{urlencode({'orderBy': 'createdAt', 'order': 'asc', **query})}")
    assert r.status_code == 200, r.get_json()
    return [i["name"] for i in r.get_json()["items"]]


def _undo(c, ids):
    return c.post(f"{API}/items/import/undo", json={"itemIds": ids})


def _hide(app, item_id):
    with app.app_context():
        db.session.get(Item, item_id).hidden = True
        db.session.commit()


def test_the_link_lists_exactly_the_imported_items_in_file_order(auth_client):
    auth_client.post(f"{API}/items", json={"name": "Before"})
    done = _import(auth_client)
    auth_client.post(f"{API}/items", json={"name": "After"})
    span = {k: done[k] for k in ("createdFrom", "createdTo")}
    assert _names(auth_client, **span) == ["Tent", "Lamp", "Boots"]
    assert _names(auth_client, **span, q="lamp") == ["Lamp"]
    assert _names(auth_client) == ["Before", "Tent", "Lamp", "Boots", "After"]
    assert auth_client.get(f"{API}/items?createdFrom=soon").status_code == 422


def test_undo_moves_exactly_those_items_to_the_trash(auth_client):
    keep = auth_client.post(f"{API}/items", json={"name": "Tent"}).get_json()["id"]
    done = _import(auth_client)
    auth_client.delete(f"{API}/items/{done['itemIds'][2]}")   # already gone: not a failure
    r = _undo(auth_client, done["itemIds"])
    assert (r.status_code, r.get_json()) == (200, {"moved": 2})
    left = auth_client.get(f"{API}/items").get_json()["items"]
    assert [i["id"] for i in left] == [keep]
    trashed = auth_client.get(f"{API}/trash").get_json()["items"]
    assert sorted(e["name"] for e in trashed) == ["Boots", "Lamp", "Tent"]
    # A second tap changes nothing, and each item can come back.
    assert _undo(auth_client, done["itemIds"]).get_json() == {"moved": 0}
    lamp = next(e["id"] for e in trashed if e["name"] == "Lamp")
    assert auth_client.post(f"{API}/trash/{lamp}/restore", json={}).status_code == 200
    assert _names(auth_client, createdFrom=done["createdFrom"], createdTo=done["createdTo"]) == ["Lamp"]


def test_undo_refuses_what_is_not_a_list_of_ids(auth_client):
    for bad in (None, [], "abc", [1], ["x"] * 101):
        assert _undo(auth_client, bad).status_code == 422, bad


def test_undo_does_not_reach_another_household(app, auth_client):
    done = _import(auth_client)
    other = app.test_client()
    other.post(f"{API}/users/register", json={"email": "o@o.com", "password": "password", "name": "O"})
    token = other.post(f"{API}/users/login",
                       json={"username": "o@o.com", "password": "password"}).get_json()["token"]
    other.environ_base["HTTP_AUTHORIZATION"] = token
    assert _undo(other, done["itemIds"]).get_json() == {"moved": 0}
    assert len(_names(auth_client)) == 3


def test_a_locked_vault_treats_a_hidden_import_as_absent(app, auth_client):
    done = _import(auth_client)
    _hide(app, done["itemIds"][0])
    span = {k: done[k] for k in ("createdFrom", "createdTo")}
    assert _names(auth_client, **span) == ["Lamp", "Boots"]
    # The same answer as for an id that never existed.
    assert _undo(auth_client, [done["itemIds"][0]]).get_json() == _undo(auth_client, ["nope"]).get_json()
    assert _undo(auth_client, done["itemIds"]).get_json() == {"moved": 2}
    with app.app_context():
        assert db.session.get(Item, done["itemIds"][0]) is not None


def test_an_import_too_big_for_the_trash_offers_no_undo(auth_client):
    done = _import(auth_client, "Name\n" + "\n".join(f"Thing {n}" for n in range(1001)))
    assert done["imported"] == 1001 and done["itemIds"] == []


def test_undo_does_not_push_older_entries_out_of_the_trash(auth_client, monkeypatch):
    def delete(name):
        item = auth_client.post(f"{API}/items", json={"name": name}).get_json()["id"]
        assert auth_client.delete(f"{API}/items/{item}").status_code == 204

    def trashed():
        return sorted(e["name"] for e in auth_client.get(f"{API}/trash").get_json()["items"])
    monkeypatch.setattr(trash, "MAX_ENTRIES", 3)
    for name in ("Old 1", "Old 2"):
        delete(name)
    assert _undo(auth_client, _import(auth_client)["itemIds"]).get_json() == {"moved": 3}
    assert trashed() == ["Boots", "Lamp", "Old 1", "Old 2", "Tent"]
    delete("Next")      # an ordinary delete in a full Trash still costs one entry, not three
    assert trashed() == ["Boots", "Lamp", "Next", "Old 2", "Tent"]
