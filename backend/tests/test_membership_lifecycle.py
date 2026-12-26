"""HH-14: owners can list and revoke invitations, remove members and hand over
ownership; invitations are bounded and stored only as a hash."""
import os

import pytest
from sqlalchemy import inspect, text

from app.extensions import db
from app.models import ApiToken, GroupInvitation, User, VaultAttempt, VaultUnlock, hash_token

H = "/api/v1"


def _invite(c, **body):
    return c.post(f"{H}/groups/invitations", json={"uses": 1, **body})


def _join(client, token, email="m@m.com"):
    """Register a member through an invitation and return their bearer token."""
    r = client.post(f"{H}/users/register", json={"email": email, "password": "password",
                                                 "name": "M", "token": token})
    assert r.status_code == 201, r.get_json()
    return client.post(f"{H}/users/login",
                       json={"username": email, "password": "password"}).get_json()["token"]


def _uid(app, email):
    with app.app_context():
        return db.session.query(User).filter_by(email=email).one().id


# --- invitations -----------------------------------------------------------

def test_only_a_hash_of_the_invitation_is_stored(app, auth_client):
    raw = _invite(auth_client).get_json()["token"]
    with app.app_context():
        stored = db.session.query(GroupInvitation).one().token
    assert stored == hash_token(raw) and stored != raw


def test_a_hashed_invitation_still_admits(app, auth_client):
    raw = _invite(auth_client).get_json()["token"]
    _join(app.test_client(), raw)


@pytest.mark.parametrize("uses", [51, -1, 1000])  # 0 has always meant the default, 1
def test_invitation_uses_are_bounded(auth_client, uses):
    assert _invite(auth_client, uses=uses).status_code == 422


@pytest.mark.parametrize("days", [0, 31, 365, -5])
def test_invitation_expiry_is_bounded(auth_client, days):
    assert _invite(auth_client, expiresAt=days).status_code == 422


def test_invitation_bounds_accept_the_limits(auth_client):
    assert _invite(auth_client, uses=50, expiresAt=30).status_code == 201
    # A date string (homebox clients) still means the 7-day default.
    assert _invite(auth_client, expiresAt="2030-01-01").status_code == 201


def test_owner_lists_invitations_without_tokens(auth_client):
    raw = _invite(auth_client, uses=3).get_json()["token"]
    listed = auth_client.get(f"{H}/groups/invitations").get_json()
    assert [i["uses"] for i in listed] == [3]
    assert raw not in str(listed) and "token" not in listed[0]


def test_owner_revokes_an_invitation_and_it_stops_working(app, auth_client):
    body = _invite(auth_client).get_json()
    assert auth_client.delete(f"{H}/groups/invitations/{body['id']}").status_code == 204
    r = app.test_client().post(f"{H}/users/register", json={
        "email": "m@m.com", "password": "password", "name": "M", "token": body["token"]})
    assert r.status_code == 422


def test_a_member_cannot_list_or_revoke_invitations(app, auth_client):
    body = _invite(auth_client).get_json()
    member = _join(app.test_client(), _invite(auth_client).get_json()["token"])
    h = {"Authorization": member}
    assert auth_client.get(f"{H}/groups/invitations", headers=h).status_code == 403
    assert auth_client.delete(f"{H}/groups/invitations/{body['id']}",
                              headers=h).status_code == 403


def test_another_household_cannot_revoke_my_invitation(app, auth_client):
    body = _invite(auth_client).get_json()
    other = app.test_client()
    other.post(f"{H}/users/register", json={"email": "o@o.com", "password": "password",
                                            "name": "O"})
    tok = other.post(f"{H}/users/login",
                     json={"username": "o@o.com", "password": "password"}).get_json()["token"]
    r = other.delete(f"{H}/groups/invitations/{body['id']}", headers={"Authorization": tok})
    assert r.status_code == 404
    with app.app_context():
        assert db.session.query(GroupInvitation).count() == 1


# --- members ---------------------------------------------------------------

@pytest.fixture()
def member(app, auth_client):
    tok = _join(app.test_client(), _invite(auth_client).get_json()["token"])
    return tok, _uid(app, "m@m.com")


def test_owner_lists_members(auth_client, member):
    listed = auth_client.get(f"{H}/groups/members").get_json()
    assert sorted(m["email"] for m in listed) == ["m@m.com", "t@t.com"]
    assert {m["email"]: m["isOwner"] for m in listed} == {"m@m.com": False, "t@t.com": True}


def test_a_member_cannot_list_members(auth_client, member):
    assert auth_client.get(f"{H}/groups/members",
                           headers={"Authorization": member[0]}).status_code == 403


def test_owner_removes_a_member_with_their_keys_and_unlocks(app, auth_client, member):
    tok, uid = member
    h = {"Authorization": tok}
    # Owner grants, the member mints a key, opens the vault, and has a failed guess.
    assert auth_client.put(f"{H}/groups/members/{uid}/owner",
                           json={"isOwner": True}).status_code == 200
    key = auth_client.post(f"{H}/tokens", json={"name": "k"}, headers=h).get_json()["token"]
    assert auth_client.post(f"{H}/vault/passphrase", json={"phrase": "open sesame"}).status_code == 200
    assert auth_client.post(f"{H}/vault/unlock", json={"phrase": "wrong"}, headers=h).status_code == 403
    assert auth_client.post(f"{H}/vault/unlock", json={"phrase": "open sesame"},
                            headers=h).status_code == 200
    assert auth_client.post(f"{H}/vault/unlock", json={"phrase": "wrong"}, headers=h).status_code == 403
    with app.app_context():
        assert db.session.query(VaultUnlock).filter_by(user_id=uid).count() == 1

    assert auth_client.delete(f"{H}/groups/members/{uid}").status_code == 204
    with app.app_context():
        assert db.session.get(User, uid) is None
        assert db.session.query(ApiToken).filter_by(user_id=uid).count() == 0
        assert db.session.query(VaultUnlock).filter_by(user_id=uid).count() == 0
        assert db.session.query(VaultAttempt).filter_by(scope_key=f"user:{uid}").count() == 0
    # Their session and their key are both dead.
    assert auth_client.get(f"{H}/users/self", headers=h).status_code == 401
    assert auth_client.get(f"{H}/users/self",
                           headers={"Authorization": f"Bearer {key}"}).status_code == 401


def test_owner_cannot_remove_themselves(app, auth_client, member):
    """Even with another owner around (so it isn't the last-owner rule refusing)."""
    me = _uid(app, "t@t.com")
    auth_client.put(f"{H}/groups/members/{member[1]}/owner", json={"isOwner": True})
    assert auth_client.delete(f"{H}/groups/members/{me}").status_code == 409
    with app.app_context():
        assert db.session.get(User, me) is not None


def test_a_member_cannot_remove_anyone(app, auth_client, member):
    owner = _uid(app, "t@t.com")
    r = auth_client.delete(f"{H}/groups/members/{owner}", headers={"Authorization": member[0]})
    assert r.status_code == 403
    with app.app_context():
        assert db.session.get(User, owner) is not None


def test_an_api_key_cannot_remove_members_or_grant_owner(auth_client, member):
    key = auth_client.post(f"{H}/tokens", json={"name": "k"}).get_json()["token"]
    h = {"Authorization": f"Bearer {key}"}
    assert auth_client.delete(f"{H}/groups/members/{member[1]}", headers=h).status_code == 403
    assert auth_client.put(f"{H}/groups/members/{member[1]}/owner", json={"isOwner": True},
                           headers=h).status_code == 403


def test_another_households_member_is_404(app, auth_client):
    other = app.test_client()
    other.post(f"{H}/users/register", json={"email": "o@o.com", "password": "password",
                                            "name": "O"})
    stranger = _uid(app, "o@o.com")
    assert auth_client.delete(f"{H}/groups/members/{stranger}").status_code == 404
    assert auth_client.put(f"{H}/groups/members/{stranger}/owner",
                           json={"isOwner": True}).status_code == 404
    with app.app_context():
        assert db.session.get(User, stranger).is_owner is True  # untouched


def test_the_member_list_flags_only_the_builtin_local_account(app, auth_client, member):
    from app.auth import DEFAULT_EMAIL, _default_user
    with app.test_request_context():
        _default_user()  # joins this (the only) household
    listed = auth_client.get(f"{H}/groups/members").get_json()
    assert {m["email"]: m["builtIn"] for m in listed} == {
        DEFAULT_EMAIL: True, "m@m.com": False, "t@t.com": False}


def test_the_builtin_local_account_cannot_be_removed(app, auth_client):
    """The HA integration token is bound to it; with one household it joins that one."""
    from app.auth import DEFAULT_EMAIL, _default_user
    with app.test_request_context():
        local_id = _default_user().id
    assert auth_client.delete(f"{H}/groups/members/{local_id}").status_code == 409
    with app.app_context():
        assert db.session.query(User).filter_by(email=DEFAULT_EMAIL).count() == 1


# --- ownership ---------------------------------------------------------------

def test_grant_then_revoke_owner(app, auth_client, member):
    tok, uid = member
    assert auth_client.put(f"{H}/groups/members/{uid}/owner",
                           json={"isOwner": True}).get_json()["isOwner"] is True
    # The new owner can now do owner things.
    assert auth_client.get(f"{H}/groups/members", headers={"Authorization": tok}).status_code == 200
    assert auth_client.put(f"{H}/groups/members/{uid}/owner",
                           json={"isOwner": False}).get_json()["isOwner"] is False
    assert auth_client.get(f"{H}/groups/members", headers={"Authorization": tok}).status_code == 403


def test_the_last_owner_cannot_be_revoked(app, auth_client):
    me = _uid(app, "t@t.com")
    assert auth_client.put(f"{H}/groups/members/{me}/owner",
                           json={"isOwner": False}).status_code == 409
    with app.app_context():
        assert db.session.get(User, me).is_owner is True


def test_an_owner_can_step_down_once_another_exists(app, auth_client, member):
    tok, uid = member
    me = _uid(app, "t@t.com")
    auth_client.put(f"{H}/groups/members/{uid}/owner", json={"isOwner": True})
    assert auth_client.put(f"{H}/groups/members/{me}/owner",
                           json={"isOwner": False}).status_code == 200
    with app.app_context():
        assert db.session.get(User, me).is_owner is False


@pytest.mark.parametrize("value", ["true", 1, None])
def test_is_owner_must_be_a_real_boolean(auth_client, member, value):
    assert auth_client.put(f"{H}/groups/members/{member[1]}/owner",
                           json={"isOwner": value}).status_code == 422


# --- migration ---------------------------------------------------------------

def _cfg(url):
    from alembic.config import Config as AlembicConfig
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    cfg.attributes["url"] = url
    return cfg


def test_migration_hashes_existing_invitations_in_place_and_round_trips(app, auth_client):
    from alembic import command
    raw = _invite(auth_client).get_json()["token"]
    with app.app_context():
        gid = db.session.query(User).filter_by(email="t@t.com").one().group_id
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()
        command.downgrade(cfg, "0020_auth_lifecycle")
        insp = inspect(db.engine)
        assert "sessions_valid_after" not in {c["name"] for c in insp.get_columns("users")}
        assert "vault_attempts" not in insp.get_table_names()
        # A pre-upgrade, plaintext invitation (what every install has today).
        with db.engine.begin() as c:
            c.execute(text("INSERT INTO group_invitations "
                           "(id, token, expires_at, uses, group_id, created_at, updated_at) "
                           "VALUES (:i, :t, :e, 1, :g, :n, :n)"),
                      {"i": "legacy-1", "t": "plain-legacy-token-32-characters",
                       "e": "2999-01-01T00:00:00", "g": gid, "n": "2026-01-01 00:00:00"})
        command.upgrade(cfg, "head")
        command.upgrade(cfg, "head")  # idempotent
        insp = inspect(db.engine)
        assert "sessions_valid_after" in {c["name"] for c in insp.get_columns("users")}
        assert "vault_attempts" in insp.get_table_names()
        tokens = {r.id: r.token for r in db.session.query(GroupInvitation).all()}
        assert tokens["legacy-1"] == hash_token("plain-legacy-token-32-characters")
        # An already-hashed row was not hashed twice.
        assert hash_token(raw) in tokens.values()
        assert db.session.query(User).filter_by(email="t@t.com").count() == 1
    # The legacy invitation still admits after the upgrade.
    _join(app.test_client(), "plain-legacy-token-32-characters")
