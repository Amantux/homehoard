"""HH-12: password / passphrase strength and persisted vault-guess counters.

bcrypt reads only the first 72 bytes, so longer secrets are refused instead of
being silently cut short; a new vault passphrase needs 8 characters; and failed
vault guesses are counted in the database (shared by every worker, surviving a
restart) on top of the in-memory limiter, which is disabled in these tests.
"""
from datetime import timedelta

import pytest

from app import create_app
from app.auth import hash_password
from app.config import Config
from app.extensions import db
from app.models import Group, User, VaultAttempt
from app.services import vault_attempts

H = "/api/v1"


def _register(client, password, email="p@p.com"):
    return client.post(f"{H}/users/register",
                       json={"email": email, "password": password, "name": "P"})


# --- account passwords ---------------------------------------------------

@pytest.mark.parametrize("password", ["a" * 73, "é" * 37, "🔑" * 19])
def test_password_over_72_bytes_is_refused(client, password):
    r = _register(client, password)
    assert r.status_code == 422
    assert "72 bytes" in r.get_json()["error"]


def test_password_of_exactly_72_bytes_is_accepted(client):
    assert _register(client, "a" * 72).status_code == 201


def test_a_different_tail_no_longer_signs_in(client):
    """The verified attack: register 72 a's + one tail, sign in with another."""
    assert _register(client, "a" * 72 + "X").status_code == 422
    r = client.post(f"{H}/users/login", json={"username": "p@p.com", "password": "a" * 72 + "Y"})
    assert r.status_code == 401


def test_change_password_refuses_over_72_bytes(auth_client):
    r = auth_client.put(f"{H}/users/change-password",
                        json={"current": "password", "new": "b" * 73})
    assert r.status_code == 422


def test_an_existing_long_password_still_signs_in(app, client):
    """No hash migration: an account made before the limit keeps working."""
    with app.app_context():
        g = Group(name="Old")
        db.session.add(g)
        db.session.flush()
        db.session.add(User(name="Old", email="old@o.com", password_hash=hash_password("c" * 90),
                            group_id=g.id, is_owner=True))
        db.session.commit()
    r = client.post(f"{H}/users/login", json={"username": "old@o.com", "password": "c" * 90})
    assert r.status_code == 200


# Minted by passlib 1.7.4 + bcrypt 4.0.1 (the pins before bcrypt 5), which dropped every
# byte past the 72nd. bcrypt 5 raises on such a secret instead, so these only verify
# while the app cuts to 72 bytes itself. The second cut lands inside an "é".
_LEGACY = [
    ("correct horse battery staple " * 3,  # 87 bytes
     "$2b$04$LssLBqh0d5TlstrJbxmWW.lzxNmCbXH6WewPwVLWQX4diP9ww/jaW"),
    ("a" + "\u00e9" * 40,  # 81 bytes
     "$2b$04$YNHWXWaoePYY3Cp5U51rwOGoTg51UAQsSYpxp2kLUBKiYBzZ10TwG"),
]


@pytest.mark.parametrize("password, legacy_hash", _LEGACY)
def test_a_long_password_hashed_by_the_old_bcrypt_still_signs_in(app, client,
                                                                 password, legacy_hash):
    with app.app_context():
        g = Group(name="Old")
        db.session.add(g)
        db.session.flush()
        db.session.add(User(name="Old", email="old@o.com", password_hash=legacy_hash,
                            group_id=g.id, is_owner=True))
        db.session.commit()
    login = {"username": "old@o.com", "password": password}
    assert client.post(f"{H}/users/login", json=login).status_code == 200
    login["password"] = password[:-30]
    assert client.post(f"{H}/users/login", json=login).status_code == 401


def test_a_long_password_for_no_such_account_is_a_401(client):
    """The dummy-hash verify that hides whether an account exists must not raise."""
    r = client.post(f"{H}/users/login", json={"username": "nobody@o.com", "password": "d" * 90})
    assert r.status_code == 401


# --- vault passphrases ---------------------------------------------------

def _set(c, phrase, current=None):
    body = {"phrase": phrase}
    if current is not None:
        body["currentPhrase"] = current
    return c.post(f"{H}/vault/passphrase", json=body)


@pytest.mark.parametrize("phrase", ["1234", "short", "seven77"])
def test_a_new_passphrase_needs_eight_characters(auth_client, phrase):
    r = _set(auth_client, phrase)
    assert r.status_code == 422 and "8" in r.get_json()["error"]
    assert auth_client.get(f"{H}/vault/status").get_json()["configured"] is False


@pytest.mark.parametrize("phrase", ["d" * 73, "ü" * 37])
def test_a_new_passphrase_over_72_bytes_is_refused(auth_client, phrase):
    assert _set(auth_client, phrase).status_code == 422


def test_eight_characters_is_enough(auth_client):
    assert _set(auth_client, "12345678").status_code == 200


def test_an_existing_short_passphrase_still_unlocks_and_can_be_replaced(app, auth_client, gid):
    from app.services import vault
    with app.app_context():
        vault.set_passphrase(db.session.get(Group, gid), "1234")
        db.session.commit()
    assert auth_client.post(f"{H}/vault/unlock", json={"phrase": "1234"}).status_code == 200
    assert _set(auth_client, "a longer one", current="1234").status_code == 200


@pytest.mark.parametrize("phrase, legacy_hash", _LEGACY)
def test_a_long_passphrase_hashed_by_the_old_bcrypt_still_unlocks(app, auth_client, gid,
                                                                  phrase, legacy_hash):
    with app.app_context():
        db.session.get(Group, gid).vault_passphrase_hash = legacy_hash
        db.session.commit()
    assert auth_client.post(f"{H}/vault/unlock", json={"phrase": phrase[:-30]}).status_code == 403
    assert auth_client.post(f"{H}/vault/unlock", json={"phrase": phrase}).status_code == 200
    assert _set(auth_client, "a shorter one", current=phrase).status_code == 200


# --- persisted failure counters -------------------------------------------

def _unlock(c, phrase):
    return c.post(f"{H}/vault/unlock", json={"phrase": phrase}).status_code


def _rows(app):
    with app.app_context():
        return {r.scope_key: r for r in db.session.query(VaultAttempt).all()}


def test_wrong_guesses_lock_out_even_the_right_phrase(app, auth_client):
    assert _set(auth_client, "open sesame").status_code == 200
    assert [_unlock(auth_client, "wrong") for _ in range(10)] == [403] * 10
    assert _unlock(auth_client, "open sesame") == 429
    rows = _rows(app)
    user_row = next(r for k, r in rows.items() if k.startswith("user:"))
    assert user_row.failures == 10 and user_row.locked_until is not None


def test_the_count_survives_a_restart_and_is_shared_across_workers(app, auth_client):
    assert _set(auth_client, "open sesame").status_code == 200
    for _ in range(10):
        _unlock(auth_client, "wrong")

    class Again(Config):  # a second process on the same database
        DATA_DIR = app.config["DATA_DIR"]
        DATABASE_URL = app.config["SQLALCHEMY_DATABASE_URI"]
        DISABLE_AUTH = False
        SECRET_KEY = app.config["SECRET_KEY"]
        RATELIMIT_ENABLED = False
        WORKER_ENABLED = False

    other = create_app(Again).test_client()
    token = auth_client.environ_base["HTTP_AUTHORIZATION"]
    r = other.post(f"{H}/vault/unlock", json={"phrase": "open sesame"},
                   headers={"Authorization": token})
    assert r.status_code == 429


def test_a_right_phrase_clears_the_count(app, auth_client):
    assert _set(auth_client, "open sesame").status_code == 200
    for _ in range(9):
        _unlock(auth_client, "wrong")
    assert _unlock(auth_client, "open sesame") == 200
    assert _rows(app) == {}


def test_a_wrong_current_phrase_on_change_counts(app, auth_client):
    assert _set(auth_client, "open sesame").status_code == 200
    for _ in range(10):
        assert _set(auth_client, "new phrase!", current="nope").status_code == 403
    assert _set(auth_client, "new phrase!", current="open sesame").status_code == 429


def test_a_locked_household_refuses_every_member(app, auth_client, gid):
    assert _set(auth_client, "open sesame").status_code == 200
    with app.app_context():
        db.session.add(VaultAttempt(scope_key=f"group:{gid}", failures=20,
                                    locked_until=vault_attempts._now() + timedelta(minutes=5)))
        db.session.commit()
    assert _unlock(auth_client, "open sesame") == 429


def test_an_expired_lockout_lets_the_next_guess_through(app, auth_client, gid):
    assert _set(auth_client, "open sesame").status_code == 200
    with app.app_context():
        db.session.add(VaultAttempt(scope_key=f"group:{gid}", failures=20,
                                    locked_until=vault_attempts._now() - timedelta(seconds=1)))
        db.session.commit()
    assert _unlock(auth_client, "open sesame") == 200


def test_lockout_doubles_and_is_capped(app, gid):
    with app.test_request_context():
        uid = "u-1"
        lengths = []
        for _ in range(vault_attempts.USER_THRESHOLD + 15):
            vault_attempts.record_failure(gid, uid)
            row = db.session.query(VaultAttempt).filter_by(scope_key=f"user:{uid}").one()
            db.session.refresh(row)
            if row.locked_until is not None:
                lengths.append(row.locked_until - row.last_failed_at)
        db.session.commit()
    assert lengths[0] == timedelta(minutes=1)
    assert lengths[1] == timedelta(minutes=2)
    assert lengths[2] == timedelta(minutes=4)
    assert lengths[-1] == timedelta(days=1)


def test_the_household_lockout_is_capped_at_15_minutes(app, gid):
    """It locks every member out, so one member guessing must not do that for hours.
    The guesser's own lockout still escalates to a day (above)."""
    with app.test_request_context():
        lengths = []
        for i in range(vault_attempts.HOUSEHOLD_THRESHOLD + 15):
            vault_attempts.record_failure(gid, f"u-{i}")  # many members, none locked alone
            row = db.session.query(VaultAttempt).filter_by(scope_key=f"group:{gid}").one()
            db.session.refresh(row)
            if row.locked_until is not None:
                lengths.append(row.locked_until - row.last_failed_at)
        db.session.commit()
    assert lengths[0] == timedelta(minutes=1)
    assert lengths[1] == timedelta(minutes=2)
    assert max(lengths) == timedelta(minutes=15) == lengths[-1]
