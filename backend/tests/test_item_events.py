"""Every item write path records what it did.

One event per change — the field, the old and new value, who did it — committed in
the same transaction as the change it describes, and nothing at all when a write
changes nothing. The paths: field edits, purchases, restocks, placements, checkout
and check-in, stocktake, merge.
"""
from app.extensions import db
from app.models import ItemEvent


def _events(app, item_id):
    """The item's log as it stands after the request — the rows are committed with
    the change they describe: (kind, field, old, new, actor), oldest first."""
    with app.app_context():
        rows = (db.session.query(ItemEvent)
                .filter_by(item_id=item_id)
                .order_by(ItemEvent.created_at, ItemEvent.id).all())
        return [(e.kind, e.field, e.old_value, e.new_value, e.actor) for e in rows]


def _made(c, **kw):
    return c.post("/api/v1/items", json=kw).get_json()


def test_an_edit_logs_one_event_per_changed_field(app, auth_client):
    item = _made(auth_client, name="Lamp", notes="brass")
    r = auth_client.put(f"/api/v1/items/{item['id']}",
                        json={"name": "Lamp II", "notes": "brass", "description": "desk"})
    assert r.status_code == 200
    got = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert got["name"] == "Lamp II"  # the change and its log committed together
    assert _events(app, item["id"]) == [
        ("edit", "name", "Lamp", "Lamp II", "T"),
        # description was never set: the column's own empty default is what it held.
        ("edit", "description", "", "desk", "T"),
    ]


def test_a_write_that_changes_nothing_logs_nothing(app, auth_client):
    item = _made(auth_client, name="Lamp", quantity=2)
    r = auth_client.put(f"/api/v1/items/{item['id']}", json={"name": "Lamp", "quantity": 2})
    assert r.status_code == 200
    assert _events(app, item["id"]) == []


def test_a_patch_logs_the_field_it_changes(app, auth_client):
    item = _made(auth_client, name="Lamp")
    r = auth_client.patch(f"/api/v1/items/{item['id']}", json={"serialNumber": "SN-1"})
    assert r.status_code == 200
    assert _events(app, item["id"]) == [("edit", "serialNumber", "", "SN-1", "T")]


def test_a_purchase_logs_the_quantity_it_brought(app, auth_client):
    item = _made(auth_client, name="Batteries", quantity=2)
    r = auth_client.post(f"/api/v1/items/{item['id']}/purchase", json={"quantity": 3})
    assert r.status_code == 200
    assert _events(app, item["id"]) == [("purchase", "quantity", "2", "5", "T")]


def test_restocking_logs_the_restock(app, auth_client):
    item = _made(auth_client, name="Paper towels", quantity=2, minQuantity=5)
    r = auth_client.post(f"/api/v1/restock/{item['id']}/restocked", json={"quantity": 3})
    assert r.status_code == 200
    assert _events(app, item["id"]) == [("restock", "quantity", "2", "5", "T")]


def test_placements_log_the_quantity_they_change(app, auth_client):
    loc = auth_client.post("/api/v1/locations", json={"name": "Attic"}).get_json()
    item = _made(auth_client, name="Paint", quantity=1)
    r = auth_client.post(f"/api/v1/items/{item['id']}/holdings",
                         json={"locationId": loc["id"], "quantity": 2})
    assert r.status_code == 201
    assert _events(app, item["id"]) == [("restock", "quantity", "1", "3", "T")]

    attic = next(h for h in auth_client.get(f"/api/v1/items/{item['id']}/holdings").get_json()
                 if h.get("location"))
    r = auth_client.put(f"/api/v1/holdings/{attic['id']}", json={"notes": "sealed"})
    assert r.status_code == 200  # a notes-only edit changes no quantity: no event
    r = auth_client.delete(f"/api/v1/holdings/{attic['id']}")
    assert r.status_code == 200
    assert _events(app, item["id"]) == [
        ("restock", "quantity", "1", "3", "T"),
        ("restock", "quantity", "3", "1", "T"),
    ]


def test_checkout_and_checkin_log_the_holder(app, auth_client):
    item = _made(auth_client, name="Ladder")
    auth_client.post(f"/api/v1/items/{item['id']}/checkout", json={"person": "Alex"})
    assert _events(app, item["id"]) == [("checkout", None, None, "Alex", "T")]

    auth_client.post(f"/api/v1/items/{item['id']}/checkin", json={})
    assert _events(app, item["id"]) == [
        ("checkout", None, None, "Alex", "T"),
        ("checkin", None, "Alex", None, "T"),
    ]


def test_editing_a_checkout_logs_the_holder_change_only(app, auth_client):
    item = _made(auth_client, name="Ladder")
    auth_client.post(f"/api/v1/items/{item['id']}/checkout", json={"person": "Alex"})
    auth_client.patch(f"/api/v1/items/{item['id']}/checkout", json={"person": "Bea"})
    # A due-date tweak is not a holder change: it adds no second event.
    auth_client.patch(f"/api/v1/items/{item['id']}/checkout", json={"due": "2027-01-15"})
    assert _events(app, item["id"]) == [
        ("checkout", None, None, "Alex", "T"),
        ("checkout", None, "Alex", "Bea", "T"),
    ]


def test_a_stocktake_logs_what_it_corrected(app, auth_client):
    loc = auth_client.post("/api/v1/locations", json={"name": "Shed"}).get_json()
    item = _made(auth_client, name="Nails", quantity=4, locationId=loc["id"])
    s = auth_client.post("/api/v1/stocktakes", json={"locationId": loc["id"]}).get_json()
    holding = auth_client.get(f"/api/v1/items/{item['id']}/holdings").get_json()[0]
    auth_client.post(f"/api/v1/stocktakes/{s['id']}/lines",
                     json={"holdingId": holding["id"], "recorded": 4, "outcome": "missing"})
    revision = auth_client.get(f"/api/v1/stocktakes/{s['id']}").get_json()["revision"]
    r = auth_client.post(f"/api/v1/stocktakes/{s['id']}/apply", json={"revision": revision})
    assert r.status_code == 200
    assert _events(app, item["id"]) == [("stocktake", "quantity", "4", "0", "T")]


def test_a_merge_logs_on_the_item_it_kept(app, auth_client):
    keep = _made(auth_client, name="Drill", quantity=1)
    source = _made(auth_client, name="Drill", quantity=2)
    r = auth_client.post(f"/api/v1/items/{keep['id']}/merge", json={"sourceId": source["id"]})
    assert r.status_code == 200
    assert _events(app, keep["id"]) == [("merge", None, None, "Drill", "T")]
    assert _events(app, source["id"]) == []


def test_a_refused_write_logs_nothing(app, auth_client):
    item = _made(auth_client, name="Flour", quantity=2)
    r = auth_client.post(f"/api/v1/items/{item['id']}/purchase", json={"quantity": -1})
    assert r.status_code >= 400
    assert _events(app, item["id"]) == []