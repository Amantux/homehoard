"""A quantity over the column's maximum says so. It used to get the sign and
decimal-places message, which 999999999999 does not break."""
import pytest

TOO_LARGE = "The quantity is too large. Enter 999,999,999 or less."


@pytest.fixture()
def item(auth_client):
    return auth_client.post("/api/v1/items", json={
        "name": "Screws", "quantity": 1, "minQuantity": 5, "targetQuantity": 9}).get_json()


def _refused(r):
    assert r.status_code == 422
    body = r.get_json()
    assert body["error"] == TOO_LARGE
    assert body["fields"]["quantity"] == TOO_LARGE


def test_create_and_edit(auth_client, item):
    _refused(auth_client.post("/api/v1/items", json={"name": "Nuts", "quantity": 999999999999}))
    _refused(auth_client.patch(f"/api/v1/items/{item['id']}", json={"quantity": "1e12"}))


def test_other_stock_changes(auth_client, item):
    loc = auth_client.post("/api/v1/locations", json={"name": "Shed"}).get_json()
    _refused(auth_client.post(f"/api/v1/items/{item['id']}/holdings",
                              json={"quantity": 999999999999, "locationId": loc["id"]}))
    _refused(auth_client.post(f"/api/v1/restock/{item['id']}/restocked", json={"quantity": 999999999999}))


@pytest.mark.parametrize("bad", [-1, -999999999999, "abc", "NaN", "Infinity", 1.2345])
def test_other_bad_quantities_keep_the_rule_message(auth_client, bad):
    r = auth_client.post("/api/v1/items", json={"name": "Nuts", "quantity": bad})
    assert r.status_code == 422
    assert "non-negative number" in r.get_json()["error"]
    assert r.get_json()["fields"]["quantity"].startswith("Enter 0 or more")


def test_the_maximum_itself_is_accepted(auth_client):
    r = auth_client.post("/api/v1/items", json={"name": "Nuts", "quantity": 999999999})
    assert r.status_code == 201


@pytest.mark.parametrize("key, label", [("minQuantity", "Restock at"), ("targetQuantity", "Restock to")])
def test_a_restock_number_over_the_maximum_is_refused_not_dropped(auth_client, item, key, label):
    text = f"“{label}” is too large. Enter 999,999,999 or less."
    before = auth_client.get("/api/v1/items").get_json()["total"]
    for r in (auth_client.post("/api/v1/items", json={"name": "Nuts", key: 999999999999}),
              auth_client.patch(f"/api/v1/items/{item['id']}", json={key: 999999999999})):
        assert (r.status_code, r.get_json()["fields"]) == (422, {key: text})
    assert auth_client.get("/api/v1/items").get_json()["total"] == before
    assert auth_client.get(f"/api/v1/items/{item['id']}").get_json()[key] == item[key]


def test_a_purchase_over_the_maximum(auth_client, item):
    _refused(auth_client.post(f"/api/v1/items/{item['id']}/purchase", json={"quantity": 999999999999}))
