"""A forgotten password: an owner resets a member's, the command resets an owner's, and a
temporary password is good for choosing a new one and nothing else."""
import logging
import os
import re
import subprocess
import sys
from datetime import timedelta

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import inspect, text

from app import create_app, reset_password
from app.config import Config
from app.extensions import db, limiter
from app.models import Group, User, VaultAttempt, VaultUnlock
from app.timeutil import utcnow

H = "/api/v1"
SHAPE = re.compile(r"([A-HJKMNP-Z2-9]{4}-){3}[A-HJKMNP-Z2-9]{4}")


def _login(app, email, password):
    return app.test_client().post(f"{H}/users/login", json={"username": email, "password": password})


def _client(app, token):
    c = app.test_client()
    c.environ_base["HTTP_AUTHORIZATION"] = token if " " in token else f"Bearer {token}"
    return c


def _user(app, email, **changes):
    with app.app_context():
        u = db.session.query(User).filter_by(email=email).one()
        for k, v in changes.items():
            setattr(u, k, v)
        db.session.commit()
        return u.id


@pytest.fixture()
def member(app, auth_client, gid):
    """m@m.com, a member of the owner's household, signed in."""
    app.test_client().post(f"{H}/users/register",
                           json={"email": "m@m.com", "password": "forgotten", "name": "M"})
    uid = _user(app, "m@m.com", group_id=gid, is_owner=False)
    c = _client(app, _login(app, "m@m.com", "forgotten").get_json()["token"])
    return type("Member", (), dict(id=uid, c=c, reset=f"{H}/groups/members/{uid}/reset-password"))


def _reset(auth_client, member):
    r = auth_client.post(member.reset, json={})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()["temporaryPassword"]


# ---- the owner's reset ------------------------------------------------------

def test_a_reset_ends_every_session_and_the_old_password(app, auth_client, member, caplog):
    assert member.c.get(f"{H}/items").status_code == 200
    with caplog.at_level(logging.INFO, logger="homehoard.auth"):
        temporary = _reset(auth_client, member)
    assert SHAPE.fullmatch(temporary)
    assert member.c.get(f"{H}/items").status_code == 401
    assert member.c.get(f"{H}/users/self").status_code == 401
    assert _login(app, "m@m.com", "forgotten").status_code == 401
    assert _login(app, "m@m.com", temporary).status_code == 200
    assert auth_client.get(f"{H}/items").status_code == 200, "the owner was signed out too"
    said = " ".join(caplog.messages)
    assert f"password reset for user {member.id} by owner" in said and temporary not in said
    assert temporary not in auth_client.get(f"{H}/groups/members").get_data(as_text=True)
    assert _reset(auth_client, member) != temporary


def test_a_temporary_password_only_lets_you_choose_a_new_one(app, auth_client, member):
    """Every registered route, so a new one is covered the day it is added."""
    temporary = _reset(auth_client, member)
    c = _client(app, _login(app, "m@m.com", temporary).get_json()["token"])
    me = c.get(f"{H}/users/self")
    assert me.status_code == 200 and me.get_json()["item"]["mustChangePassword"] is True

    open_to_it = {"/users/self GET", "/users/change-password PUT", "/users/logout POST", "/users/login POST"}
    tried = 0
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith(H + "/"):
            continue
        path = re.sub(r"<[^>]+>", "x", rule.rule)
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            if f"{rule.rule[len(H):]} {method}" in open_to_it:
                continue
            r = c.open(path, method=method, json={})
            assert r.status_code == 403, (method, rule.rule, r.status_code)
            assert r.get_json()["code"] == "password_change_required"
            tried += 1
    assert tried > 100

    wrong = c.put(f"{H}/users/change-password", json={"current": "forgotten", "new": "brand-new-1"})
    assert wrong.status_code == 400
    same = c.put(f"{H}/users/change-password", json={"current": temporary, "new": temporary})
    assert same.status_code == 422 and "not the temporary" in same.get_json()["error"]
    assert c.get(f"{H}/items").status_code == 403

    done = c.put(f"{H}/users/change-password", json={"current": temporary, "new": "brand-new-1"})
    assert done.status_code == 200
    c = _client(app, done.get_json()["token"])
    assert c.get(f"{H}/items").status_code == 200
    assert c.get(f"{H}/users/self").get_json()["item"]["mustChangePassword"] is False
    assert _login(app, "m@m.com", temporary).status_code == 401
    assert _login(app, "m@m.com", "brand-new-1").status_code == 200


def test_an_ordinary_password_change_asks_nothing_new(auth_client):
    r = auth_client.put(f"{H}/users/change-password", json={"current": "password", "new": "password"})
    assert r.status_code == 200


def test_who_cannot_be_reset(app, auth_client, member):
    me = _user(app, "t@t.com")
    own = auth_client.post(f"{H}/groups/members/{me}/reset-password", json={})
    assert own.status_code == 409 and "Change password" in own.get_json()["error"]

    _user(app, "m@m.com", is_owner=True)
    other = auth_client.post(member.reset, json={})
    assert other.status_code == 403 and "another owner" in other.get_json()["error"]

    _user(app, "m@m.com", is_owner=False, ha_user_id="ha-1")
    ha = auth_client.post(member.reset, json={})
    assert ha.status_code == 409 and "Home Assistant" in ha.get_json()["error"]

    _user(app, "m@m.com", ha_user_id=None)
    assert member.c.get(f"{H}/items").status_code == 200, "a refused reset ended their session"
    assert _login(app, "m@m.com", "forgotten").status_code == 200


def test_only_a_signed_in_owner_of_the_same_household_can_reset(app, auth_client, member):
    assert member.c.post(member.reset, json={}).status_code == 403
    assert app.test_client().post(member.reset, json={}).status_code == 401
    for access in ("write", "read"):
        key = auth_client.post(f"{H}/tokens", json={"name": access, "access": access}).get_json()["token"]
        assert _client(app, key).post(member.reset, json={}).status_code == 403
    app.test_client().post(f"{H}/users/register",
                           json={"email": "o@o.com", "password": "password", "name": "O"})
    stranger = _client(app, _login(app, "o@o.com", "password").get_json()["token"])
    r = stranger.post(member.reset, json={})
    assert r.status_code == 404
    assert r.get_json() == stranger.post(f"{H}/groups/members/none/reset-password", json={}).get_json()
    assert _login(app, "m@m.com", "forgotten").status_code == 200


def test_there_is_nothing_to_reset_in_open_mode(noauth_app):
    c = noauth_app.test_client()
    c.get(f"{H}/me")
    with noauth_app.app_context():
        u = User(name="M", email="m@m.com", password_hash="x", group_id=db.session.query(Group).one().id)
        db.session.add(u)
        db.session.commit()
        uid = u.id
    r = c.post(f"{H}/groups/members/{uid}/reset-password", json={})
    assert r.status_code == 409 and "Sign-in is off" in r.get_json()["error"]
    with noauth_app.app_context():
        assert db.session.get(User, uid).password_hash == "x"


class TestWithTheRateLimiterOn:
    @pytest.fixture()
    def app(self, tmp_path):
        class Limited(Config):
            DATA_DIR = str(tmp_path)
            DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
            DISABLE_AUTH = False
            SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
            RATELIMIT_ENABLED = True
            RATELIMIT_STORAGE_URI = "memory://"
            PROXY_HOPS = 0
            WORKER_ENABLED = False
            ALLOW_REGISTRATION = True

        app = create_app(Limited)
        yield app
        limiter.reset()
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def test_a_reset_closes_the_vault_and_clears_the_lockout_of_the_old_password(
            self, app, auth_client, member):
        with app.app_context():
            db.session.add_all([
                VaultUnlock(group_id=db.session.get(User, member.id).group_id, user_id=member.id,
                            credential_fingerprint="f"),
                VaultAttempt(scope_key=f"login:reauth:{member.id}", failures=99,
                             last_failed_at=utcnow(), locked_until=utcnow() + timedelta(hours=1))])
            db.session.commit()
        temporary = _reset(auth_client, member)
        with app.app_context():
            assert db.session.query(VaultUnlock).filter_by(user_id=member.id).count() == 0
        c = _client(app, _login(app, "m@m.com", temporary).get_json()["token"])
        assert c.put(f"{H}/users/change-password",
                     json={"current": temporary, "new": "brand-new-1"}).status_code == 200

    def test_resets_are_rate_limited(self, auth_client, member):
        codes = [auth_client.post(member.reset, json={}).status_code for _ in range(11)]
        assert codes == [200] * 10 + [429]


def test_an_api_key_of_that_person_keeps_working(app, auth_client):
    """A forgotten password must not stop an automation. The key is its own credential."""
    key = auth_client.post(f"{H}/tokens", json={"name": "k"}).get_json()["token"]
    _user(app, "t@t.com", must_change_password=True)
    assert _client(app, key).get(f"{H}/items").status_code == 200
    assert auth_client.get(f"{H}/items").status_code == 403


# ---- the command ------------------------------------------------------------

def test_the_command_resets_an_owner(app, auth_client):
    code, said = reset_password.reset(app, " T@T.com ")
    temporary = SHAPE.search(said).group()
    assert code == 0
    assert auth_client.get(f"{H}/users/self").status_code == 401
    c = _client(app, _login(app, "t@t.com", temporary).get_json()["token"])
    assert c.get(f"{H}/items").status_code == 403


def test_the_command_says_when_there_is_nothing_to_reset(app, auth_client):
    assert reset_password.reset(app, "no@one.com") == (1, "No account has this email. Nothing changed.")
    _user(app, "t@t.com", ha_user_id="ha-1")
    code, said = reset_password.reset(app, "t@t.com")
    assert code == 1 and "Home Assistant" in said


def test_the_command_waits_for_a_backup(app, auth_client):
    from app.backup_guard import FLAG
    flag = os.path.join(app.config["DATA_DIR"], FLAG)
    os.makedirs(os.path.dirname(flag), exist_ok=True)
    open(flag, "w").close()
    code, said = reset_password.reset(app, "t@t.com")
    os.remove(flag)
    assert code == 1 and "backup is in progress" in said
    assert _login(app, "t@t.com", "password").status_code == 200


def test_the_command_as_it_is_typed(app, auth_client):
    data = app.config["DATA_DIR"]
    env = {**os.environ, "HBOX_DATA_DIR": data, "HBOX_DISABLE_AUTH": "false",
           "HBOX_DATABASE_URL": f"sqlite:///{data}/test.db",
           "HBOX_SECRET_KEY": app.config["SECRET_KEY"]}
    done = subprocess.run([sys.executable, "-m", "app.reset_password", "t@t.com"], env=env,
                          cwd=os.path.dirname(os.path.dirname(reset_password.__file__)),
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    temporary = SHAPE.search(done.stdout).group()
    assert temporary not in done.stderr
    assert _login(app, "t@t.com", temporary).status_code == 200


def test_as_root_the_command_becomes_the_owner_of_the_data(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "stat", lambda _p: type("S", (), {"st_uid": 1000, "st_gid": 999}))
    for name in ("setgroups", "setgid", "setuid"):
        monkeypatch.setattr(os, name, lambda v, name=name: calls.append((name, v)))
    reset_password._become_data_owner(str(tmp_path))
    assert calls == [("setgroups", []), ("setgid", 999), ("setuid", 1000)]


# ---- the column -------------------------------------------------------------

def test_0027_round_trip(app, auth_client):
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    cfg.attributes["url"] = app.config["SQLALCHEMY_DATABASE_URI"]
    with app.app_context():
        def column():
            return [(c["nullable"], str(c["type"])) for c in inspect(db.engine).get_columns("users")
                    if c["name"] == "must_change_password"]
        built = column()
        assert built and built[0][0] is False
        db.session.remove()
        db.engine.dispose()
        command.downgrade(cfg, "0026_trash")
        assert column() == []
        command.upgrade(cfg, "head")
        command.upgrade(cfg, "head")
        assert column() == built
        with db.engine.connect() as c:
            assert c.execute(text("SELECT email, must_change_password FROM users")).all() == [("t@t.com", 0)]
