from datetime import datetime, timedelta

from app.extensions import db
from app.models import Item


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def test_summary_shape(auth_client):
    loc = auth_client.post("/api/v1/locations", json={"name": "Garage"}).get_json()
    auth_client.post("/api/v1/bins", json={"name": "Box", "locationId": loc["id"]})
    # An item with a warranty expiring in ~15 days.
    soon = (datetime.utcnow() + timedelta(days=15)).isoformat()
    item = auth_client.post("/api/v1/items", json={"name": "Router"}).get_json()
    auth_client.put(
        f"/api/v1/items/{item['id']}",
        json={"name": "Router", "warrantyExpires": soon, "insured": True,
              "purchasePrice": 100, "quantity": 1},
    )

    s = auth_client.get("/api/v1/ha/summary").get_json()
    assert s["health"] is True
    assert s["totals"]["items"] == 1
    assert s["totals"]["bins"] == 1
    assert s["totals"]["locations"] == 1
    assert s["totals"]["insuredValue"] == 100
    assert s["warrantiesExpiring"]["days30"] == 1
    assert s["warrantiesExpiring"]["items"][0]["name"] == "Router"


def test_summary_maintenance_overdue(auth_client):
    item = auth_client.post("/api/v1/items", json={"name": "Furnace"}).get_json()
    past = (datetime.utcnow() - timedelta(days=3)).isoformat()
    auth_client.post(
        f"/api/v1/items/{item['id']}/maintenance",
        json={"name": "Filter change", "scheduledDate": past},
    )
    s = auth_client.get("/api/v1/ha/summary").get_json()
    assert s["maintenance"]["overdue"] == 1
    assert s["maintenance"]["entries"][0]["overdue"] is True


def test_calendar_events(auth_client):
    item = auth_client.post("/api/v1/items", json={"name": "TV"}).get_json()
    exp = (datetime.utcnow() + timedelta(days=40)).isoformat()
    auth_client.put(
        f"/api/v1/items/{item['id']}",
        json={"name": "TV", "warrantyExpires": exp},
    )
    events = auth_client.get("/api/v1/ha/calendar").get_json()
    assert any(e["category"] == "warranty" and "TV" in e["summary"] for e in events)
    # each event has start/end for an all-day calendar entry
    assert all("start" in e and "end" in e for e in events)


def test_ha_requires_auth(client):
    assert client.get("/api/v1/ha/summary").status_code == 401


# --- what Home Assistant keeps ------------------------------------------------

def test_hidden_items_stay_out_of_every_list_ha_keeps_even_unlocked(auth_client, app):
    """These lists outlive any unlock: HA keeps them in sensor attributes and history.
    The integration's credential can be the unlocked one (the MCP server shares it),
    so a lock check is not enough."""
    soon = (datetime.utcnow() + timedelta(days=15)).isoformat()
    for name in ("AA batteries", "Secret Refill"):
        item = _item(auth_client, name, quantity=1, minQuantity=4, warrantyExpires=soon)
        assert auth_client.post(f"/api/v1/items/{item['id']}/checkout", json={}).status_code == 200
        auth_client.post(f"/api/v1/items/{item['id']}/maintenance",
                         json={"name": f"Service {name}", "scheduledDate": "2020-01-01"})
        if name == "Secret Refill":
            with app.app_context():
                db.session.get(Item, item["id"]).hidden = True
                db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    assert auth_client.post(
        "/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200
    # The unlock took: the app itself shows the hidden item to this credential.
    assert "Secret Refill" in auth_client.get("/api/v1/restock").get_data(as_text=True)

    r = auth_client.get("/api/v1/ha/summary")
    summary = r.get_json()

    assert "Secret Refill" not in r.get_data(as_text=True)
    for rows in (summary["restock"]["items"], summary["recentItems"],
                 summary["checkedOutItems"], summary["warrantiesExpiring"]["items"]):
        assert [x["name"] for x in rows] == ["AA batteries"]
    assert [x["name"] for x in summary["maintenance"]["entries"]] == ["Service AA batteries"]
    assert summary["restock"]["count"] == 1
    assert summary["totals"]["checkedOut"] == 1
