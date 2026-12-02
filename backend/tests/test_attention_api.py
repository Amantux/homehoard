"""HTTP surface for the attention ack / snooze / clear / undo endpoints.

POST /attention/ack        one-tap acknowledge (until_date cleared) — create or update
POST /attention/snooze      snooze (until_date = today + days) — create or update
DELETE /attention/ack/<kind>/<item_id>  clear the ack — the row reappears
POST /attention/undo        undo (clear) a previous ack / snooze — the row reappears
"""
from datetime import datetime, timedelta

from app.extensions import db
from app.models import AttentionAck, Item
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


def test_undo_clears_the_ack_and_restores_the_row_to_active(auth_client, app, gid):
    """POST /attention/undo — the reversal behind the "Recently handled" feed's Undo
    button. Undoing clears the ack, so the row flips back to active and the undone
    action drops out of the recent-actions log (which is read off the ack rows)."""
    item = _item(auth_client)
    assert auth_client.post("/api/v1/attention/ack", json={
        "kind": "checkout", "itemId": item["id"], "reason": "borrowed for the deck",
    }).status_code == 201
    assert len(auth_client.get("/api/v1/attention/hidden").get_json()["items"]) == 1
    assert len(auth_client.get("/api/v1/attention/recent").get_json()["items"]) == 1

    r = auth_client.post("/api/v1/attention/undo", json={"kind": "checkout", "itemId": item["id"]})
    assert r.status_code == 204

    with app.app_context():
        assert _ack_row(gid, "checkout", item["id"]) is None  # cleared -> the row is active again

    # The alert reads as live again, and the undone action is gone from the log.
    assert auth_client.get("/api/v1/attention/hidden").get_json()["items"] == []
    assert auth_client.get("/api/v1/attention/recent").get_json()["items"] == []

    # Undoing an already-undone action is a clean no-op — the household can redo.
    assert auth_client.post("/api/v1/attention/undo", json={"kind": "checkout", "itemId": item["id"]}).status_code == 204


def test_the_same_action_can_be_applied_again_after_undo(auth_client, app, gid):
    """Undo does not fence the household off: re-acking the same (kind, item) after an
    undo is an ordinary new action — the ack upsert, never a stack."""
    item = _item(auth_client)
    assert auth_client.post("/api/v1/attention/ack", json={
        "kind": "checkout", "itemId": item["id"], "reason": "borrowed for the deck",
    }).status_code == 201
    assert auth_client.post("/api/v1/attention/undo", json={"kind": "checkout", "itemId": item["id"]}).status_code == 204

    r = auth_client.post("/api/v1/attention/ack", json={
        "kind": "checkout", "itemId": item["id"], "reason": "back in the shed",
    })
    assert r.status_code == 201
    with app.app_context():
        assert len(_acks(gid, "checkout", item["id"])) == 1  # upsert, not a stack
        assert _ack_row(gid, "checkout", item["id"]).reason == "back in the shed"
    assert len(auth_client.get("/api/v1/attention/recent").get_json()["items"]) == 1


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
    assert auth_client.post("/api/v1/attention/undo", json={"kind": "checkout"}).status_code == 422
    assert auth_client.post("/api/v1/attention/undo", json={
        "kind": "nope", "itemId": item["id"]}).status_code == 422
    assert auth_client.post("/api/v1/attention/undo", json={
        "kind": "checkout", "itemId": "does-not-exist"}).status_code == 404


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


def test_recent_lists_the_last_ack_actions_newest_first(auth_client, app, gid):
    """GET /attention/recent — the same shape the digest's recentActions carries: the last
    acknowledgement / snooze actions, newest first, an undone action already gone."""
    with app.app_context():
        drill = Item(name="Drill", group_id=gid, checked_out=True, checked_out_to="Bob",
                     checkout_due=datetime.utcnow() - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=drill.id,
                                    reason="borrowed for the deck",
                                    acked_at=datetime(2026, 11, 27, 9, 0, 0)))
        db.session.commit()
        drill_id = drill.id

    r = auth_client.get("/api/v1/attention/recent")
    assert r.status_code == 200
    assert r.get_json() == {
        "items": [{
            "action": "ack", "kind": "checkout", "itemId": drill_id, "name": "Drill",
            "timestamp": "2026-11-27T09:00:00+00:00", "untilDate": None,
        }],
    }


def test_recent_returns_last_ten_newest_first_and_excludes_undone(auth_client, app, gid):
    """The ~10-entry window and the undo rule, at the HTTP surface: the household's most
    recent acknowledgement / snooze actions, newest first, and an action whose ack was
    undone is no longer listed."""
    base = datetime(2026, 11, 20, 8, 0, 0)
    with app.app_context():
        items = []
        for n in range(12):
            it = Item(name=f"Drill {n}", group_id=gid, checked_out=True, checked_out_to="Bob",
                      checkout_due=datetime.utcnow() - timedelta(days=2))
            db.session.add(it)
            db.session.flush()
            db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=it.id,
                                        reason="borrowed", acked_at=base + timedelta(hours=n)))
            items.append(it)
        db.session.commit()
        undone_id = items[2].id  # older than the ~10 most recent -> outside the window

    r = auth_client.get("/api/v1/attention/recent")
    assert r.status_code == 200
    actions = r.get_json()["items"]
    assert len(actions) == 10
    assert [a["name"] for a in actions] == [f"Drill {n}" for n in range(11, 1, -1)]
    assert all(a["action"] == "ack" for a in actions)
    assert any(a["itemId"] == undone_id for a in actions)

    # An undone action (its ack cleared) drops out of the log — the log is read off the
    # ack rows themselves, so the undo removes the entry rather than marking it.
    with app.app_context():
        db.session.delete(
            db.session.query(AttentionAck).filter_by(group_id=gid, kind="checkout",
                                                     item_id=undone_id).one())
        db.session.commit()
    undone = auth_client.get("/api/v1/attention/recent").get_json()["items"]
    assert all(a["itemId"] != undone_id for a in undone)
