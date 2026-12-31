"""HH-18: quantity moves and checkouts are serialised per item.

Two requests are forced to overlap by stalling each one AFTER it has read the item
(the stall sits in a helper that runs after the lock and before the write). Without
the per-item lock both read the same state and both write: a double checkout, or
stock moved twice. With it the second request waits and then sees the first's result.
"""
import threading
import time

from app.api import checkout as checkout_api
from app.api import holdings as holdings_api

H = "/api/v1"


def _two(app, token, calls):
    """Run both (method, path, json) requests at once; returns their status codes."""
    out, gate = [None, None], threading.Barrier(2)

    def run(i, method, path, body):
        c = app.test_client()
        gate.wait()
        out[i] = getattr(c, method)(H + path, json=body,
                                    headers={"Authorization": token}).status_code

    ts = [threading.Thread(target=run, args=(i, *call)) for i, call in enumerate(calls)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    return out


def _token(auth_client):
    return auth_client.environ_base["HTTP_AUTHORIZATION"]


def test_simultaneous_checkouts_only_one_wins(app, auth_client, monkeypatch):
    item = auth_client.post(f"{H}/items", json={"name": "Drill"}).get_json()
    real = checkout_api.parse_due

    def slow(*a):
        time.sleep(0.4)
        return real(*a)
    monkeypatch.setattr(checkout_api, "parse_due", slow)

    codes = _two(app, _token(auth_client),
                 [("post", f"/items/{item['id']}/checkout", {"person": "A"}),
                  ("post", f"/items/{item['id']}/checkout", {"person": "B"})])
    assert sorted(codes) == [200, 409], codes
    hist = auth_client.get(f"{H}/items/{item['id']}/checkout").get_json()["history"]
    assert [e["action"] for e in hist] == ["out"]  # one entry, not two


def test_simultaneous_moves_cannot_move_the_same_stock_twice(app, auth_client, monkeypatch):
    b1 = auth_client.post(f"{H}/bins", json={"name": "One"}).get_json()
    b2 = auth_client.post(f"{H}/bins", json={"name": "Two"}).get_json()
    item = auth_client.post(f"{H}/items", json={"name": "Screws", "quantity": 10,
                                                "binId": b1["id"]}).get_json()
    hid = auth_client.get(f"{H}/items/{item['id']}/holdings").get_json()[0]["id"]
    real = holdings_api._placement

    def slow(data):
        time.sleep(0.4)
        return real(data)
    monkeypatch.setattr(holdings_api, "_placement", slow)

    body = {"toBinId": b2["id"], "quantity": 6}
    codes = _two(app, _token(auth_client),
                 [("post", f"/holdings/{hid}/move", body),
                  ("post", f"/holdings/{hid}/move", body)])
    assert sorted(codes) == [200, 422], codes  # 6 + 6 > 10: the second is refused
    assert auth_client.get(f"{H}/items/{item['id']}").get_json()["quantity"] == 10
