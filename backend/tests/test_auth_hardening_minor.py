"""HH-24 auth items: required JWT claims, ingress identity only under the
Supervisor, no account deletion by API key, and a login limiter that a direct
client can't dodge by rotating X-Forwarded-For."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app import create_app
from app.config import Config
from app.extensions import db, limiter
from app.models import User

H = "/api/v1"
INGRESS = {"REMOTE_ADDR": "172.30.32.2"}


# --- required JWT claims ---------------------------------------------------

@pytest.mark.parametrize("drop", ["exp", "iat", "sub"])
def test_a_jwt_missing_a_standard_claim_is_refused(app, auth_client, drop):
    with app.app_context():
        uid = db.session.query(User).filter_by(email="t@t.com").one().id
    now = datetime.now(timezone.utc) - timedelta(seconds=5)
    claims = {"sub": uid, "iat": now, "exp": now + timedelta(hours=1)}
    claims.pop(drop)
    token = jwt.encode(claims, app.config["SECRET_KEY"], algorithm="HS256")
    r = auth_client.get(f"{H}/users/self", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_decode_token_requires_the_claims_too(app):
    from app.auth import decode_token
    with app.app_context():
        no_exp = jwt.encode({"sub": "x", "iat": datetime.now(timezone.utc)},
                            app.config["SECRET_KEY"], algorithm="HS256")
        assert decode_token(no_exp) is None


# --- ingress identity only under the Supervisor ----------------------------

def _ha_me(c):
    return c.get(f"{H}/me", headers={"X-Remote-User-Id": "ha-1",
                                     "X-Remote-User-Display-Name": "Alex"},
                 environ_overrides=INGRESS)


@pytest.fixture()
def standalone(tmp_path, monkeypatch):
    """A plain-Docker app (no SUPERVISOR_TOKEN), unlike conftest's add-on model."""
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)

    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/s.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        WORKER_ENABLED = False

    app = create_app(C)
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_ingress_headers_are_ignored_outside_home_assistant(standalone):
    """Standalone Docker: any container can hold 172.30.32.2."""
    assert standalone.config["INGRESS_TRUSTED"] is False
    assert _ha_me(standalone.test_client()).status_code == 401
    with standalone.app_context():
        assert db.session.query(User).filter_by(ha_user_id="ha-1").count() == 0


def test_ingress_headers_are_honoured_under_the_supervisor(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")

    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/h.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        WORKER_ENABLED = False

    app = create_app(C)
    try:
        assert app.config["INGRESS_TRUSTED"] is True
        r = _ha_me(app.test_client())
        assert r.status_code == 200 and r.get_json()["name"] == "Alex"
    finally:
        with app.app_context():
            db.session.remove()
            db.drop_all()


def test_anti_framing_headers_stay_on_for_that_peer_outside_home_assistant(standalone):
    r = standalone.test_client().get(f"{H}/status", environ_overrides=INGRESS)
    assert r.headers.get("X-Frame-Options") == "SAMEORIGIN"


# --- DELETE /users/self -----------------------------------------------------

def test_an_api_key_cannot_delete_the_account(app, auth_client):
    key = auth_client.post(f"{H}/tokens", json={"name": "k"}).get_json()["token"]
    r = auth_client.delete(f"{H}/users/self", headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 403
    with app.app_context():
        assert db.session.query(User).filter_by(email="t@t.com").count() == 1


# --- login limiter with PROXY_HOPS ------------------------------------------

@pytest.fixture()
def proxied(tmp_path):
    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/p.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = True
        RATELIMIT_STORAGE_URI = "memory://"
        PROXY_HOPS = 1
        WORKER_ENABLED = False

    app = create_app(C)
    yield app.test_client()
    limiter.reset()
    with app.app_context():
        db.session.remove()
        db.drop_all()


def _attempt(c, i, peer="203.0.113.9"):
    return c.post(f"{H}/users/login",
                  json={"username": f"u{i}@x.com", "password": "wrong-password"},
                  headers={"X-Forwarded-For": f"10.{i // 250}.{i % 250}.1"},
                  environ_base={"REMOTE_ADDR": peer}).status_code


def test_rotating_x_forwarded_for_from_one_peer_is_still_capped(proxied):
    codes = [_attempt(proxied, i) for i in range(61)]
    assert 429 not in codes[:60]
    assert codes[60] == 429


def test_the_peer_cap_is_per_peer(proxied):
    for i in range(60):
        _attempt(proxied, i)
    assert _attempt(proxied, 999, peer="203.0.113.10") != 429
