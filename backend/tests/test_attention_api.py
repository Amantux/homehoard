"""HTTP surface for the attention ack / snooze / clear endpoints.

POST /attention/ack        one-tap acknowledge (until_date cleared) — create or update
POST /attention/snooze      snooze (until_date = today + days) — create or update
DELETE /attention/ack/<kind>/<item_id>  clear the ack — the row reappears
"""
from datetime import timedelta

from app.extensions import db
from app.models import AttentionAck
from app.timeutil import to_local, utcnow


def _item(client, name="Drill"):
    return client.post("/api/v1/items", json={"name": name}).get_json()


def _register(client, email):
    client.post("/api/v1/users/register",
                json={"email": email, "password": "password", "name": email})
    return client.post("/api/v1/users/login",
                       json={"username": email, "password": "password"}).get_json()["token"]


def _ack_row(group_id, kind, item_id):
    return (
        db.session.query(AttentionAck)
        .filter_by(group_id=group_id, kind=kind, item_id=item_id)
        .first()
    )


def _acks(group_id, kind, item_id):
    return (db.session.query(AttentionAck)
            .filter_by(group_id=group_id, kind=kind, item_id=item_id).all())


def test_ack_creates_then_updates(auth_client, app, gid):
    item = _item(auth_client)
    r = auth_client.post("/api/v1/attention/ack", json={
        "kind": "checkout", "itemId": item["id"], "reason": "borrowed for the deck",
    })
    assert r.status_code == 201
    out = r.get_json()
    assert out["kind"] == "checkout"
    assert out["itemId"] == item["id"]
    assert out["reason"] == "borrowed for the deck"
    assert out["untilDate"] is None
    assert out["ackedAt"]

    with app.app_context():
        ack = _ack_row(gid, "checkout", item["id"])
        assert ack is not None
        assert ack.reason == "borrowed for the deck"
        assert ack.until_date is None  # pure ack -> closed

    # A re-ack updates the SAME row: fresh reason, cleared until_date — never a
    # second ack stacking up under a new row.
    r2 = auth_client.post("/api/v1/attention/ack", json={
        "kind": "checkout", "itemId": item["id"], "reason": "back in the shed",
    })
    assert r2.status_code == 200
    assert r2.get_json()["reason"] == "back in the shed"
    with app.app_context():
        assert len(_acks(gid, "checkout", item["id"])) == 1
        assert _acks(gid, "checkout", item["id"])[0].until_date is None


def test_snooze_sets_until_date(auth_client, app, gid):
    item = _item(auth_client)
    r = auth_client.post("/api/v1/attention/snooze", json={
        "kind": "restock", "itemId": item["id"], "days": 3, "reason": "buy more",
    })
    assert r.status_code == 201
    out = r.get_json()
    assert out["kind"] == "restock"
    assert out["itemId"] == item["id"]
    with app.app_context():
        today = to_local(utcnow()).date()
    assert out["untilDate"] == (today + timedelta(days=3)).isoformat()

    with app.app_context():
        ack = _ack_row(gid, "restock", item["id"])
        assert ack is not None
        assert ack.until_date == today + timedelta(days=3)
        assert ack.reason == "buy more"


def test_delete_clears_the_ack(auth_client, app, gid):
    item = _item(auth_client)
    assert auth_client.post("/api/v1/attention/ack", json={
        "kind": "warranty", "itemId": item["id"],
    }).status_code == 201
    r = auth_client.delete(f"/api/v1/attention/ack/warranty/{item['id']}")
    assert r.status_code == 204
    with app.app_context():
        assert _ack_row(gid, "warranty", item["id"]) is None


def test_ack_from_another_group_is_not_found(auth_client, app, client):
    item = _item(auth_client)
    token_b = _register(client, "b@b.com")
    r = client.post("/api/v1/attention/ack", json={"kind": "checkout", "itemId": item["id"]},
                    headers={"Authorization": token_b})
    assert r.status_code == 404, "a foreign group must not ack an item it cannot see"

    # ...while the caller's own household still acks normally.
    assert auth_client.post("/api/v1/attention/ack", json={
        "kind": "checkout", "itemId": _item(auth_client, "Own")["id"],
    }).status_code == 201


def test_attention_endpoints_validate(auth_client, app):
    item = _item(auth_client)
    assert auth_client.post("/api/v1/attention/ack", json={
        "kind": "nope", "itemId": item["id"]}).status_code == 422
    assert auth_client.post("/api/v1/attention/ack", json={"kind": "checkout"}).status_code == 422
    assert auth_client.post("/api/v1/attention/ack", json={
        "kind": "checkout", "itemId": "does-not-exist"}).status_code == 404
    assert auth_client.post("/api/v1/attention/snooze", json={
        "kind": "checkout", "itemId": item["id"], "days": 0}).status_code == 422
    assert auth_client.post("/api/v1/attention/snooze", json={
        "kind": "checkout", "itemId": item["id"], "days": 2.5}).status_code == 422


def test_hidden_lists_the_live_acknowised_rows_with_reason_and_until(auth_client, app, gid):
    """The dashboard's "Show N acknowledged" reveal reads this: the rows the household
    set aside, each with the reason and snooze-until that hide it, so the user can
    un-ack from the dashboard."""
    item = _item(auth_client, "Drill")
    batteries = _item(auth_client, "AA batteries")

    assert auth_client.get("/api/v1/attention/hidden").get_json()["items"] == []

    assert auth_client.post("/api/v1/attention/ack", json={
        "kind": "checkout", "itemId": item["id"], "reason": "borrowed for the deck",
    }).status_code == 201
    assert auth_client.post("/api/v1/attention/snooze", json={
        "kind": "restock", "itemId": batteries["id"], "days": 3, "reason": "buy more",
    }).status_code == 201

    rows = {r["kind"]: r for r in auth_client.get("/api/v1/attention/hidden").get_json()["items"]}
    assert set(rows) == {"checkout", "restock"}
    assert rows["checkout"]["name"] == "Drill"
    assert rows["checkout"]["reason"] == "borrowed for the deck"
    assert rows["checkout"]["untilDate"] is None  # a pure ack closes, hides till cleared
    assert rows["restock"]["name"] == "AA batteries"
    assert rows["restock"]["untilDate"] == (to_local(utcnow()).date() + timedelta(days=3)).isoformat()


def test_clearing_the_ack_takes_the_row_out_of_the_hidden_list(auth_client, app, gid):
    item = _item(auth_client)
    assert auth_client.post("/api/v1/attention/ack", json={
        "kind": "warranty", "itemId": item["id"]}).status_code == 201
    assert len(auth_client.get("/api/v1/attention/hidden").get_json()["items"]) == 1
    assert auth_client.delete(f"/api/v1/attention/ack/warranty/{item['id']}").status_code == 204
    assert auth_client.get("/api/v1/attention/hidden").get_json()["items"] == []


def test_a_snooze_hides_only_until_its_until_date(auth_client, app, gid):
    item = _item(auth_client)
    assert auth_client.post("/api/v1/attention/snooze", json={
        "kind": "checkout", "itemId": item["id"], "days": 3}).status_code == 201
    assert [r["kind"] for r in auth_client.get("/api/v1/attention/hidden").get_json()["items"]] == ["checkout"]

    with app.app_context():
        ack = _ack_row(gid, "checkout", item["id"])
        ack.until_date = to_local(utcnow()).date() - timedelta(days=1)  # the snooze ran out
        db.session.commit()
    assert auth_client.get("/api/v1/attention/hidden").get_json()["items"] == []
