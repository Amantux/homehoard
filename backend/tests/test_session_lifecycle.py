"""HH-11: a JWT dies at sign-out, refresh chains are capped, and changing the
login email takes the current password."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import User

H = "/api/v1"
LOGIN = {"username": "t@t.com", "password": "password"}


def _me(client, token):
    return client.get(f"{H}/users/self", headers={"Authorization": token})


def _login(client):
    return client.post(f"{H}/users/login", json=LOGIN).get_json()["token"]


def _forged(app, *, oiat_days_ago, iat_seconds_ago=5, exp_hours=1):
    """A validly-signed JWT whose original sign-in was `oiat_days_ago`."""
    with app.app_context():
        uid = db.session.query(User).filter_by(email="t@t.com").one().id
        now = datetime.now(timezone.utc)
        iat = now - timedelta(seconds=iat_seconds_ago)
        oiat = int((now - timedelta(days=oiat_days_ago)).timestamp())
        return "Bearer " + jwt.encode(
            {"sub": uid, "iat": iat, "exp": now + timedelta(hours=exp_hours), "oiat": oiat},
            app.config["SECRET_KEY"], algorithm="HS256")


# --- sign-out ------------------------------------------------------------

def test_logout_revokes_the_token_that_signed_out(auth_client):
    token = auth_client.environ_base["HTTP_AUTHORIZATION"]
    assert _me(auth_client, token).status_code == 200
    assert auth_client.post(f"{H}/users/logout").status_code == 200
    assert _me(auth_client, token).status_code == 401


def test_logout_revokes_the_users_other_sessions(auth_client):
    other = _login(auth_client)
    assert _me(auth_client, other).status_code == 200
    auth_client.post(f"{H}/users/logout")
    assert _me(auth_client, other).status_code == 401


def test_signing_in_again_after_logout_works(auth_client):
    auth_client.post(f"{H}/users/logout")
    fresh = _login(auth_client)
    assert _me(auth_client, fresh).status_code == 200


def test_legacy_token_without_ims_is_revoked_by_logout(app, auth_client):
    with app.app_context():
        uid = db.session.query(User).filter_by(email="t@t.com").one().id
    now = datetime.now(timezone.utc) - timedelta(seconds=3)
    legacy = "Bearer " + jwt.encode({"sub": uid, "iat": now, "exp": now + timedelta(hours=1)},
                                    app.config["SECRET_KEY"], algorithm="HS256")
    assert _me(auth_client, legacy).status_code == 200
    auth_client.post(f"{H}/users/logout")
    assert _me(auth_client, legacy).status_code == 401


def test_one_users_logout_leaves_another_user_signed_in(client):
    for email in ("a@a.com", "b@b.com"):
        client.post(f"{H}/users/register", json={"email": email, "password": "password",
                                                  "name": email})
    a = client.post(f"{H}/users/login",
                    json={"username": "a@a.com", "password": "password"}).get_json()["token"]
    b = client.post(f"{H}/users/login",
                    json={"username": "b@b.com", "password": "password"}).get_json()["token"]
    client.post(f"{H}/users/logout", headers={"Authorization": a})
    assert _me(client, a).status_code == 401
    assert _me(client, b).status_code == 200


# --- refresh chains ------------------------------------------------------

def test_refresh_keeps_the_original_sign_in_time(app, auth_client):
    first = auth_client.environ_base["HTTP_AUTHORIZATION"]
    oiat = jwt.decode(first.split()[1], options={"verify_signature": False})["oiat"]
    r = auth_client.get(f"{H}/users/refresh")
    assert r.status_code == 200
    renewed = jwt.decode(r.get_json()["token"].split()[1], options={"verify_signature": False})
    assert renewed["oiat"] == oiat


def test_refresh_of_a_too_old_chain_is_refused(app, auth_client):
    old = _forged(app, oiat_days_ago=31)
    assert _me(auth_client, old).status_code == 200  # still valid until its own exp
    r = auth_client.get(f"{H}/users/refresh", headers={"Authorization": old})
    assert r.status_code == 401


def test_refresh_near_the_cap_cannot_extend_past_it(app, auth_client):
    near = _forged(app, oiat_days_ago=29.99)
    r = auth_client.get(f"{H}/users/refresh", headers={"Authorization": near})
    assert r.status_code == 200
    body = jwt.decode(r.get_json()["token"].split()[1], options={"verify_signature": False})
    assert body["exp"] <= body["oiat"] + 30 * 24 * 3600


# --- email change --------------------------------------------------------

def _email(app):
    with app.app_context():
        return db.session.query(User).filter_by(name="T").one().email


@pytest.mark.parametrize("extra", [{}, {"currentPassword": "wrong"}, {"currentPassword": 1}])
def test_email_change_needs_the_current_password(app, auth_client, extra):
    r = auth_client.put(f"{H}/users/self", json={"email": "new@t.com", "name": "Renamed", **extra})
    assert r.status_code == 400
    assert _email(app) == "t@t.com"
    with app.app_context():  # nothing else in the request was applied either
        assert db.session.query(User).filter_by(email="t@t.com").one().name == "T"


def test_email_change_with_the_current_password_works(app, auth_client):
    r = auth_client.put(f"{H}/users/self",
                        json={"email": "new@t.com", "currentPassword": "password"})
    assert r.status_code == 200 and r.get_json()["item"]["email"] == "new@t.com"


def test_name_change_needs_no_password(auth_client):
    r = auth_client.put(f"{H}/users/self", json={"name": "Tee", "email": "t@t.com"})
    assert r.status_code == 200 and r.get_json()["item"]["name"] == "Tee"


@pytest.fixture()
def ingress_client(tmp_path):
    class C(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/i.db"
        DISABLE_AUTH = True
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        WORKER_ENABLED = False

    app = create_app(C)
    app.config["UNDER_SUPERVISOR"] = True
    c = app.test_client()
    c.environ_base.update({"REMOTE_ADDR": "172.30.32.2", "HTTP_X_REMOTE_USER_ID": "ha-1"})
    yield c
    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_ingress_user_cannot_set_an_email_but_can_rename(ingress_client):
    r = ingress_client.put(f"{H}/users/self",
                           json={"email": "me@x.com", "currentPassword": "anything"})
    assert r.status_code == 403
    r = ingress_client.put(f"{H}/users/self", json={"name": "Alice"})
    assert r.status_code == 200 and r.get_json()["item"]["name"] == "Alice"
