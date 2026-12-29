"""The item history: one writer, the actor is the signed-in user, the newest 200 kept
per item, and the Trash takes the log with the item and brings it back on restore."""
import io
import zipfile

from app.auth import load_current_user
from app.extensions import db
from app.models import Item, ItemEvent
from app.services import history
from flask import g

H = "/api/v1"
ID = "X-HomeHoard-Trash-Id"


def _item(app, auth_client, name="Lamp"):
    r = auth_client.post(f"{H}/items", json={"name": name})
    assert r.status_code == 201, r.get_data(as_text=True)
    with app.app_context():
        return db.session.query(Item).filter_by(name=name).one().id


def _log(app, auth_client, item_id, kind, field=None, old=None, new=None):
    """One log_event, the way an API path calls it: in a request that holds the
    signed-in user (the actor), committed the way that path commits. Returns the row
    as a tuple: the event detaches when the request ends."""
    with app.test_request_context(headers={
            "Authorization": auth_client.environ_base["HTTP_AUTHORIZATION"]}):
        user = load_current_user()
        g.current_user, g.current_group = user, user.group
        event = history.log_event(
            db.session, db.session.get(Item, item_id), kind,
            field=field, old=old, new=new)
        row = (event.id, event.item_id, event.actor, event.kind, event.field,
               event.old_value, event.new_value)
        db.session.commit()
        return row


def test_log_event_records_who_did_what(app, auth_client, gid):
    item_id = _item(app, auth_client)
    row = _log(app, auth_client, item_id, "edit", field="name", old="Lamp", new="Lamp II")
    assert row[1:] == (item_id, "T", "edit", "name", "Lamp", "Lamp II")
    with app.app_context():
        e = db.session.get(ItemEvent, row[0])
        assert db.session.query(ItemEvent).count() == 1
    assert (e.actor, e.kind, e.field, e.old_value, e.new_value) == (
        "T", "edit", "name", "Lamp", "Lamp II")
    assert e.created_at is not None


def test_log_event_stringifies_values_and_keeps_absence_null(app, auth_client, gid):
    item_id = _item(app, auth_client)
    _log(app, auth_client, item_id, "purchase", field="quantity", old=2, new=3)
    _log(app, auth_client, item_id, "edit", field="insured", old=False, new=True)
    _log(app, auth_client, item_id, "checkout")  # a checkout has no single field
    with app.app_context():
        rows = {r.kind: r for r in db.session.query(ItemEvent).all()}
    assert (rows["purchase"].old_value, rows["purchase"].new_value) == ("2", "3")
    assert (rows["edit"].old_value, rows["edit"].new_value) == ("False", "True")
    checkout = rows["checkout"]
    assert (checkout.field, checkout.old_value, checkout.new_value) == (None, None, None)


def test_the_log_keeps_the_newest_200(app, auth_client, gid):
    item_id = _item(app, auth_client)
    with app.test_request_context(headers={
            "Authorization": auth_client.environ_base["HTTP_AUTHORIZATION"]}):
        user = load_current_user()
        g.current_user, g.current_group = user, user.group
        item = db.session.get(Item, item_id)
        for i in range(205):  # one write path's worth of events, pruned as they land
            history.log_event(db.session, item, "edit",
                              field=f"field-{i}", old=str(i), new=str(i))
        db.session.commit()
    with app.app_context():
        rows = (db.session.query(ItemEvent)
                .order_by(ItemEvent.created_at, ItemEvent.id).all())
    assert len(rows) == 200
    assert [r.old_value for r in rows] == [str(i) for i in range(5, 205)]


def test_trash_takes_the_log_out_of_lists_exports_and_back(app, auth_client, gid):
    item_id = _item(app, auth_client, name="Zqxjgone Lamp")
    _log(app, auth_client, item_id, "edit", field="notes", old="old", new="Zqxjgone note")

    r = auth_client.delete(f"{H}/items/{item_id}")
    assert r.status_code == 204
    with app.app_context():
        assert db.session.query(ItemEvent).count() == 0, "the log went with the item"
    for path in ("/items", "/items/export", "/ha/summary"):
        assert "Zqxjgone" not in auth_client.get(H + path).get_data(as_text=True), path
    zf = zipfile.ZipFile(io.BytesIO(auth_client.get(f"{H}/backup").get_data()))
    assert zf.namelist() == ["homehoard.db"]
    assert b"Zqxjgone" not in zf.read("homehoard.db")

    trash_id = r.headers[ID]
    assert auth_client.post(f"{H}/trash/{trash_id}/restore").status_code == 200
    with app.app_context():
        rows = db.session.query(ItemEvent).all()
    assert len(rows) == 1
    assert (rows[0].item_id, rows[0].actor, rows[0].kind, rows[0].field,
            rows[0].old_value, rows[0].new_value) == (
        item_id, "T", "edit", "notes", "old", "Zqxjgone note")