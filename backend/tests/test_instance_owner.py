"""`owner_required` proves ownership of the caller's OWN household, and outside the add-on
anyone can register and own a new one. So whatever reaches across households needs the
instance's owner: the owner of its earliest-created household that a person can sign in to.
"""
import io
import zipfile
from datetime import datetime

import pytest

from app.extensions import db
from app.integration_token import ensure_integration_token
from app.models import Item, User


def _register(app, email):
    c = app.test_client()
    r = c.post("/api/v1/users/register",
               json={"email": email, "password": "password", "name": email})
    assert r.status_code == 201, r.get_data(as_text=True)
    c.environ_base["HTTP_AUTHORIZATION"] = c.post(
        "/api/v1/users/login", json={"username": email, "password": "password"}).get_json()["token"]
    return c


def _ingress(app, ha_id):
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = "172.30.32.2"
    c.environ_base["HTTP_X_REMOTE_USER_ID"] = ha_id
    return c


def _no_copying(monkeypatch):
    """Stands in for the real migration, and returns what it was asked to copy to."""
    copied = []
    monkeypatch.setattr("app.services.db_copy.migrate_sqlite_to_postgres",
                        lambda _source, target: copied.append(target) or {"total": 1})
    return copied


def test_a_stranger_who_registers_cannot_download_the_instance(auth_client, app):
    """Registering made them an owner, of a household of their own, and that was all this
    asked: they got every household's rows and files, password and API key hashes included."""
    assert auth_client.post("/api/v1/items", json={"name": "Operator's Telescope"}).status_code == 201
    stranger = _register(app, "s@s.com")

    r = stranger.get("/api/v1/backup")

    assert r.status_code == 403, "a stranger downloaded the whole instance"
    assert b"Telescope" not in r.get_data()
    assert auth_client.get("/api/v1/backup").status_code == 200


def test_a_stranger_who_registers_cannot_copy_the_instance_out(auth_client, app, monkeypatch):
    """The same data, into a database of their choosing."""
    copied = _no_copying(monkeypatch)
    stranger = _register(app, "s@s.com")
    target = {"targetUrl": "postgresql://stranger/db"}

    assert stranger.post("/api/v1/migrate/postgres", json=target).status_code == 403
    assert copied == [], "a stranger copied the whole instance out"

    assert auth_client.post("/api/v1/migrate/postgres", json=target).status_code == 200
    assert copied == ["postgresql://stranger/db"]


# Every owner_required route that reaches across households. The rest are household-scoped:
# see test_the_other_owner_routes_stay_in_the_callers_household.
_WHOLE_INSTANCE = [
    ("GET", "/backup", None),
    ("POST", "/migrate/postgres", {"targetUrl": "postgresql://h/d"}),
    ("GET", "/db/target", None),
    ("PUT", "/settings/chat", {"stream": True}),
    ("GET", "/settings/ai", None),
    ("PUT", "/settings/ai", {"provider": "ollama"}),
    ("GET", "/settings/ai/jobs", None),
    ("PUT", "/settings/ai/jobs", {}),
    ("GET", "/settings/ai/providers", None),
    ("POST", "/settings/ai/models", {}),
    ("POST", "/tokens", {"name": "logs", "scope": "debug"}),
]


@pytest.mark.parametrize("method, path, body", _WHOLE_INSTANCE)
def test_only_the_instance_owner_reaches_what_crosses_households(method, path, body, auth_client,
                                                                 app, monkeypatch):
    _no_copying(monkeypatch)
    monkeypatch.setattr("app.services.ai.provider_config.list_models", lambda _eff: [])
    stranger = _register(app, "s@s.com")

    def send(c):
        return c.open(f"/api/v1{path}", method=method, json=body)

    assert send(stranger).status_code == 403, "a stranger reached it"
    r = send(auth_client)
    assert r.status_code < 300, r.get_data(as_text=True)


def test_a_stranger_cannot_change_the_chat_default_for_everyone(auth_client, app):
    """It is one value for the whole instance, whatever the card calls it. Reading it stays
    open to any member."""
    stranger = _register(app, "s@s.com")

    assert stranger.put("/api/v1/settings/chat", json={"stream": True}).status_code == 403

    assert auth_client.get("/api/v1/settings/chat").get_json()["stream"] is False
    assert stranger.get("/api/v1/settings/chat").status_code == 200


def test_a_strangers_hidden_item_does_not_turn_off_the_operators_backup(auth_client, app, monkeypatch):
    """Only the caller's own vault can stop it, or anyone could switch off the operator's
    backup by registering and hiding something. The copy is the whole instance's, so theirs
    comes along: DOCS says so."""
    copied = _no_copying(monkeypatch)
    stranger = _register(app, "s@s.com")
    item = stranger.post("/api/v1/items", json={"name": "Stranger's Secret"}).get_json()
    assert stranger.post("/api/v1/vault/passphrase", json={"phrase": "mine only"}).status_code == 200
    assert stranger.patch(f"/api/v1/items/{item['id']}", json={"hidden": True}).status_code == 200
    assert stranger.get("/api/v1/vault/status").get_json()["hiddenCount"] == 1

    r = auth_client.get("/api/v1/backup")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert b"Stranger's Secret" in zipfile.ZipFile(io.BytesIO(r.get_data())).read("homehoard.db")
    assert auth_client.post("/api/v1/migrate/postgres",
                            json={"targetUrl": "postgresql://h/d"}).status_code == 200
    assert copied == ["postgresql://h/d"]


def test_the_instance_owner_is_the_earliest_household_then_the_lowest_id(auth_client, app):
    """Not whoever registered first, should the two ever differ, and not the lowest id: ids
    are random."""
    stranger = _register(app, "s@s.com")

    def households(first, second):
        with app.app_context():
            for email, created in (("t@t.com", first), ("s@s.com", second)):
                db.session.query(User).filter_by(email=email).one().group.created_at = created
            db.session.commit()

    def reaches():
        return (auth_client.get("/api/v1/db/target").status_code,
                stranger.get("/api/v1/db/target").status_code)

    assert reaches() == (200, 403)
    households(datetime(2021, 1, 1), datetime(2020, 1, 1))
    assert reaches() == (403, 200)
    households(datetime(2020, 1, 1), datetime(2020, 1, 1))
    with app.app_context():
        lowest = min(u.group_id for u in db.session.query(User))
        t_is_lowest = db.session.query(User).filter_by(email="t@t.com").one().group_id == lowest
    assert reaches() == ((200, 403) if t_is_lowest else (403, 200))


def test_a_household_nobody_owns_does_not_count(auth_client, app):
    """It would leave no admin: its members are refused by owner_required."""
    stranger = _register(app, "s@s.com")
    with app.app_context():
        db.session.query(User).filter_by(email="t@t.com").one().is_owner = False
        db.session.commit()

    assert stranger.get("/api/v1/db/target").status_code == 200


def test_the_first_to_register_can_back_up_a_default_docker_install(app, monkeypatch):
    """The entrypoint's integration token makes a household before anyone can register, and
    the backup refuses API keys. Going by that household, nobody could take one at all."""
    copied = _no_copying(monkeypatch)
    token = ensure_integration_token(app)
    first, second = _register(app, "a@a.com"), _register(app, "b@b.com")
    machine = app.test_client()
    machine.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {token}"
    target = {"targetUrl": "postgresql://h/d"}

    assert first.get("/api/v1/backup").status_code == 200
    assert first.post("/api/v1/migrate/postgres", json=target).status_code == 200
    assert copied == ["postgresql://h/d"]
    for c in (second, machine):
        assert c.get("/api/v1/backup").status_code == 403
        assert c.post("/api/v1/migrate/postgres", json=target).status_code == 403
    assert copied == ["postgresql://h/d"]


@pytest.mark.parametrize("which", ["app", "noauth_app"])
def test_the_add_ons_ha_owner_can_back_up_and_a_member_cannot(which, request):
    app = request.getfixturevalue(which)
    ensure_integration_token(app)
    owner, member = _ingress(app, "alice"), _ingress(app, "bob")

    assert owner.get("/api/v1/backup").status_code == 200
    assert owner.get("/api/v1/db/target").status_code == 200
    assert member.get("/api/v1/backup").status_code == 403


def test_open_modes_shared_local_user_can_back_up(noauth_app):
    assert noauth_app.test_client().get("/api/v1/backup").status_code == 200


def test_the_other_owner_routes_stay_in_the_callers_household(auth_client, app):
    """What the classification of the remaining owner_required routes rests on: tokens, the
    household's name and invitations, its passphrase and reset, and background jobs."""
    item = auth_client.post("/api/v1/items", json={"name": "Operator's Secret"}).get_json()
    assert auth_client.post("/api/v1/vault/passphrase", json={"phrase": "theirs too"}).status_code == 200
    assert auth_client.patch(f"/api/v1/items/{item['id']}", json={"hidden": True}).status_code == 200
    key = auth_client.post("/api/v1/tokens", json={"name": "key"}).get_json()
    stranger = _register(app, "s@s.com")

    assert key["id"] not in [t["id"] for t in stranger.get("/api/v1/tokens").get_json()]
    assert stranger.delete(f"/api/v1/tokens/{key['id']}").status_code == 404

    assert stranger.put("/api/v1/groups", json={"name": "Mine"}).status_code == 200
    assert auth_client.get("/api/v1/groups").get_json()["name"] != "Mine"

    invite = stranger.post("/api/v1/groups/invitations", json={"uses": 1}).get_json()["token"]
    joined = app.test_client().post("/api/v1/users/register", json={
        "email": "j@j.com", "password": "password", "name": "J", "token": invite})
    assert joined.status_code == 201, joined.get_data(as_text=True)
    with app.app_context():
        users = {u.email: u.group_id for u in db.session.query(User)}
    assert users["j@j.com"] == users["s@s.com"] != users["t@t.com"]

    assert stranger.post("/api/v1/vault/passphrase", json={"phrase": "mine only"}).status_code == 200
    assert stranger.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": 0}).get_json()["destroyed"] == 0
    with app.app_context():
        assert db.session.get(Item, item["id"]) is not None, "a reset destroyed another household's"
    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": "theirs too"}).status_code == 200

    assert stranger.post("/api/v1/jobs/categorize", json={}).status_code == 202
    assert [j["kind"] for j in stranger.get("/api/v1/jobs").get_json()["items"]] == ["categorize"]
    assert auth_client.get("/api/v1/jobs").get_json()["items"] == []
