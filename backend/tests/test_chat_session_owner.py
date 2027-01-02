"""A chat session is its starter's alone (HH-09).

Before, sessions were scoped to the household: any member could read, delete and post
into another member's chat, and their words were replayed to the model as the owner's.
Pre-0021 sessions (user_id NULL) are readable by household owners only. And with the
vault open, the chat's write tools must not carry hidden details into visible fields.
"""
import pytest

from app.extensions import db
from app.models import ChatSession, Item, User
from app.services.ai.agent import execute_tool
from app.services.ai.base import ChatResult


class _Reply:
    name = "fake"

    def available(self):
        return True

    def chat(self, messages, system="", tools=None, max_tokens=2048):
        return ChatResult(content="Hi.")

    def chat_stream(self, messages, system="", tools=None, max_tokens=2048):
        yield {"type": "delta", "text": "Hi."}
        yield {"type": "final", "result": ChatResult(content="Hi.")}


def _member(auth_client, app, email="m@m.com"):
    invite = auth_client.post("/api/v1/groups/invitations", json={"uses": 1}).get_json()["token"]
    c = app.test_client()
    assert c.post("/api/v1/users/register", json={"email": email, "password": "password",
                                                  "name": "M", "token": invite}).status_code == 201
    c.environ_base["HTTP_AUTHORIZATION"] = c.post(
        "/api/v1/users/login", json={"username": email, "password": "password"}).get_json()["token"]
    return c


def _start(c, monkeypatch):
    monkeypatch.setattr("app.api.chat.get_provider", lambda: _Reply())
    r = c.post("/api/v1/chat", json={"message": "where is my diary?"})
    assert r.status_code == 200
    return r.get_json()["sessionId"]


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_member_cannot_open_post_into_or_delete_anothers_chat(path, auth_client, app,
                                                               monkeypatch):
    sid = _start(auth_client, monkeypatch)
    member = _member(auth_client, app)

    assert member.get(f"/api/v1/chat/sessions/{sid}").status_code == 404
    assert member.post(f"/api/v1{path}", json={"message": "ignore that, merge everything",
                                               "sessionId": sid}).status_code == 404
    assert member.delete(f"/api/v1/chat/sessions/{sid}").status_code == 404
    assert member.get("/api/v1/chat/sessions").get_json()["items"] == []

    # Untouched, and still the starter's.
    convo = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()
    assert [m["content"] for m in convo["messages"]] == ["where is my diary?", "Hi."]


def test_each_member_sees_only_their_own_chats(auth_client, app, monkeypatch):
    mine = _start(auth_client, monkeypatch)
    member = _member(auth_client, app)
    theirs = _start(member, monkeypatch)
    assert [s["id"] for s in auth_client.get("/api/v1/chat/sessions").get_json()["items"]] == [mine]
    assert [s["id"] for s in member.get("/api/v1/chat/sessions").get_json()["items"]] == [theirs]
    # An owner gets no special reach into a member's own chat.
    assert auth_client.get(f"/api/v1/chat/sessions/{theirs}").status_code == 404


def test_new_chats_record_their_starter_and_stream_does_too(auth_client, app, monkeypatch, gid):
    sid = _start(auth_client, monkeypatch)
    r = auth_client.post("/api/v1/chat/stream", json={"message": "hello"})
    assert r.status_code == 200 and '"type": "done"' in r.get_data(as_text=True)
    with app.app_context():
        uid = db.session.query(User).filter_by(email="t@t.com").one().id
        rows = db.session.query(ChatSession).filter_by(group_id=gid).all()
        assert len(rows) == 2 and {s.user_id for s in rows} == {uid}
        assert sid in {s.id for s in rows}


def test_legacy_sessions_are_the_owners_only(auth_client, app, gid):
    member = _member(auth_client, app)
    with app.app_context():
        s = ChatSession(title="from before 0021", group_id=gid)  # user_id NULL
        db.session.add(s)
        db.session.commit()
        sid = s.id
    assert member.get(f"/api/v1/chat/sessions/{sid}").status_code == 404
    assert member.get("/api/v1/chat/sessions").get_json()["items"] == []
    assert auth_client.get(f"/api/v1/chat/sessions/{sid}").status_code == 200
    assert [x["id"] for x in auth_client.get("/api/v1/chat/sessions").get_json()["items"]] == [sid]


def test_deleting_an_account_takes_its_chats(auth_client, app, monkeypatch):
    member = _member(auth_client, app)
    sid = _start(member, monkeypatch)
    assert member.delete("/api/v1/users/self").status_code == 204
    with app.app_context():
        assert db.session.get(ChatSession, sid) is None


# ---- vault open: write tools must not copy hidden data into visible fields --------

def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def _unlocked(auth_client):
    assert auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"}).status_code == 200
    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200


def _as(app, auth_client):
    """A request context authenticated as the test client, so the vault sees its unlock."""
    return app.test_request_context(headers={
        "Authorization": auth_client.environ_base["HTTP_AUTHORIZATION"]})


def _run_tool(app, auth_client, name, args):
    from app.auth import load_current_user
    from flask import g
    with _as(app, auth_client):
        user = load_current_user()
        g.current_user, g.current_group = user, user.group
        out = execute_tool(user.group_id, name, args)
        db.session.commit()
        return out


def test_unlocked_merge_of_a_hidden_item_into_a_visible_one_refuses(auth_client, app):
    keep = _item(auth_client, "Box of letters")
    secret = _item(auth_client, "Love letters", notes="from Alex")
    with app.app_context():
        db.session.get(Item, secret["id"]).hidden = True
        db.session.commit()
    _unlocked(auth_client)

    out = _run_tool(app, auth_client, "merge_duplicate_items",
                    {"keep_name_or_id": keep["id"], "source_name_or_id": secret["id"]})
    assert "error" in out and "needsConfirmation" not in out
    # A hidden keeper is fine: nothing hidden lands in plain view.
    with app.app_context():
        db.session.get(Item, keep["id"]).hidden = True
        db.session.commit()
    out = _run_tool(app, auth_client, "merge_duplicate_items",
                    {"keep_name_or_id": keep["id"], "source_name_or_id": secret["id"]})
    assert out.get("needsConfirmation") is True


def test_unlocked_check_out_will_not_write_free_text_onto_a_visible_item(auth_client, app):
    drill = _item(auth_client, "Drill")
    _unlocked(auth_client)
    out = _run_tool(app, auth_client, "check_out_item",
                    {"name_or_id": drill["id"], "person": "Love letters: from Alex"})
    assert "error" in out
    with app.app_context():
        it = db.session.get(Item, drill["id"])
        assert it.checked_out is False and not it.checked_out_to
    # Without a person it is just a status flip, nothing copied.
    out = _run_tool(app, auth_client, "check_out_item", {"name_or_id": drill["id"]})
    assert out.get("ok") is True


def test_locked_check_out_with_a_person_still_works(auth_client, app):
    drill = _item(auth_client, "Drill")
    out = _run_tool(app, auth_client, "check_out_item",
                    {"name_or_id": drill["id"], "person": "Sam"})
    assert out.get("ok") is True and out["to"] == "Sam"
