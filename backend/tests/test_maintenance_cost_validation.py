"""Maintenance cost is refused when negative, as item prices are (test_data_hardening)."""
import pytest

H = "/api/v1"


@pytest.mark.parametrize("cost", [-5, "-0.01"])
def test_negative_maintenance_cost_is_422_on_create(auth_client, cost):
    item = auth_client.post(f"{H}/items", json={"name": "Furnace"}).get_json()
    r = auth_client.post(f"{H}/items/{item['id']}/maintenance",
                         json={"name": "Filter", "cost": cost})
    assert r.status_code == 422
    assert r.get_json()["error"] == "cost must not be negative"
    assert auth_client.get(f"{H}/items/{item['id']}/maintenance").get_json()["entries"] == []


def test_negative_maintenance_cost_is_422_on_update(auth_client):
    item = auth_client.post(f"{H}/items", json={"name": "Furnace"}).get_json()
    made = auth_client.post(f"{H}/items/{item['id']}/maintenance",
                            json={"name": "Filter", "cost": 12}).get_json()
    url = f"{H}/items/{item['id']}/maintenance/{made['id']}"
    assert auth_client.put(url, json={"cost": -1}).status_code == 422
    assert auth_client.put(url, json={"cost": "-0.01"}).status_code == 422
    kept = auth_client.get(f"{H}/items/{item['id']}/maintenance").get_json()["entries"]
    assert kept[0]["cost"] == 12


@pytest.mark.parametrize("cost", [0, 0.0, 49.99])
def test_zero_and_positive_maintenance_cost_are_accepted(auth_client, cost):
    item = auth_client.post(f"{H}/items", json={"name": "Furnace"}).get_json()
    made = auth_client.post(f"{H}/items/{item['id']}/maintenance",
                            json={"name": "Filter", "cost": cost})
    assert made.status_code == 201
    url = f"{H}/items/{item['id']}/maintenance/{made.get_json()['id']}"
    assert auth_client.put(url, json={"cost": cost}).status_code == 200
