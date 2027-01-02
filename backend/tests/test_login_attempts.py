"""Failed sign-ins are counted in the database (services/login_attempts.py).

The in-memory limiter is per gunicorn worker and forgets on restart.
``limiter.reset()`` stands in for both here: it is exactly what a restart, or the
other worker's empty counters, look like to an attacker. Each test then checks
that the database count still holds.
"""
from datetime import timedelta

import pytest
from sqlalchemy.exc import OperationalError

from app import create_app
from app.config import Config
from app.extensions import db, limiter
from app.models import VaultAttempt
from app.services import login_attempts
from app.services.vault_attempts import Policy


def _make(tmp_path, hops=0):
    class Limited(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = True
        RATELIMIT_STORAGE_URI = "memory://"
        PROXY_HOPS = hops
        WORKER_ENABLED = False
        ALLOW_REGISTRATION = True

    return create_app(Limited)


@pytest.fixture()
def app(tmp_path):
    app = _make(tmp_path)
    yield app
    limiter.reset()
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    c = app.test_client()
    r = c.post("/api/v1/users/register",
               json={"email": "o@o.com", "password": "password", "name": "O"})
    assert r.status_code == 201
    limiter.reset()
    return c


def _login(c, email="o@o.com", password="wrong", addr="10.0.0.5", xff=None):
    headers = {"X-Forwarded-For": xff} if xff else {}
    return c.post("/api/v1/users/login", json={"username": email, "password": password},
                  environ_overrides={"REMOTE_ADDR": addr}, headers=headers)


def test_an_account_lockout_survives_a_restart(client):
    for _ in range(login_attempts.ACCOUNT.threshold):
        assert _login(client).status_code == 401
    limiter.reset()  # a restart, or the other worker
    # The right password is not even tried during the lockout.
    assert _login(client, password="password").status_code == 429


def test_a_correct_sign_in_forgets_the_failures(client):
    for _ in range(login_attempts.ACCOUNT.threshold - 1):
        assert _login(client).status_code == 401
    assert _login(client, password="password").status_code == 200
    limiter.reset()
    for _ in range(login_attempts.ACCOUNT.threshold - 1):
        assert _login(client).status_code == 401
    assert _login(client, password="password").status_code == 200


def test_a_lockout_says_nothing_about_whether_the_account_exists(client):
    for email in ("o@o.com", "nobody@o.com"):
        for _ in range(login_attempts.ACCOUNT.threshold):
            assert _login(client, email).status_code == 401
        limiter.reset()
        assert _login(client, email).status_code == 429


def test_a_stranger_cannot_lock_the_owner_out_from_elsewhere(client):
    for _ in range(login_attempts.ACCOUNT.threshold):
        _login(client, addr="203.0.113.9")
    limiter.reset()
    assert _login(client, addr="203.0.113.9", password="password").status_code == 429
    assert _login(client, addr="10.0.0.5", password="password").status_code == 200


def _shift_clock(monkeypatch, by):
    from app.services import vault_attempts

    later = vault_attempts._now() + by
    monkeypatch.setattr(vault_attempts, "_now", lambda: later)
    monkeypatch.setattr(login_attempts, "_now", lambda: later)


def test_one_address_for_everyone_only_pauses_the_owner(client, monkeypatch):
    """Behind a proxy with PROXY_HOPS unset (or a shared NAT) the attacker and the
    owner are one address. Ten wrong passwords may pause the owner's sign-in, but
    one more guess after the pause must not lock them out again: that would keep
    them out with a request every few minutes, past restarts."""
    for _ in range(login_attempts.ACCOUNT.threshold):
        assert _login(client).status_code == 401
    assert _login(client, password="password").status_code == 429
    limiter.reset()
    _shift_clock(monkeypatch, login_attempts.ACCOUNT.max_lock + timedelta(seconds=1))
    assert _login(client).status_code == 401  # the attacker's next guess
    limiter.reset()
    assert _login(client, password="password").status_code == 200


def test_spraying_from_one_address_is_capped_after_a_restart(client, monkeypatch):
    monkeypatch.setattr(login_attempts, "ADDRESS", Policy(
        4, max_lock=timedelta(minutes=1), first_lock=timedelta(minutes=1),
        forget_after=timedelta(minutes=1)))
    for i in range(4):
        assert _login(client, f"u{i}@o.com").status_code == 401
    limiter.reset()
    assert _login(client, "fresh@o.com").status_code == 429
    # A pause, never a growing lockout: and a sign-in doesn't lift it.
    assert _login(client, password="password").status_code == 429


def test_a_forged_forwarded_for_is_capped_at_the_tcp_peer(tmp_path, monkeypatch):
    app = _make(tmp_path, hops=1)
    try:
        c = app.test_client()
        monkeypatch.setattr(login_attempts, "PEER", Policy(
            3, max_lock=timedelta(minutes=1), first_lock=timedelta(minutes=1),
            forget_after=timedelta(minutes=1)))
        # A fresh X-Forwarded-For (so a fresh client address) every attempt.
        for i in range(3):
            assert _login(c, f"u{i}@o.com", addr="10.0.0.7",
                          xff=f"198.51.100.{i}").status_code == 401
        limiter.reset()
        assert _login(c, "x@o.com", addr="10.0.0.7", xff="198.51.100.99").status_code == 429
    finally:
        limiter.reset()
        with app.app_context():
            db.session.remove()
            db.drop_all()


def test_a_broken_counter_never_blocks_or_500s_a_sign_in(client, monkeypatch):
    def boom(*_a, **_k):
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    monkeypatch.setattr(login_attempts, "is_locked", boom)
    monkeypatch.setattr(login_attempts, "bump", boom)
    monkeypatch.setattr(login_attempts, "clear", boom)
    assert _login(client).status_code == 401
    assert _login(client, password="password").status_code == 200


def test_a_backup_in_progress_does_not_fail_a_sign_in(client, monkeypatch):
    from app.backup_guard import BackupInProgress

    def paused():
        raise BackupInProgress()

    monkeypatch.setattr(login_attempts, "refuse_during_backup", paused)
    assert _login(client).status_code == 401
    assert _login(client, password="password").status_code == 200


def test_change_password_guesses_survive_a_restart(client):
    tok = _login(client, password="password").get_json()["token"]

    def guess(current):
        return client.put("/api/v1/users/change-password",
                          json={"current": current, "new": "new-password-1"},
                          headers={"Authorization": tok}).status_code

    for _ in range(login_attempts.REAUTH.threshold):
        assert guess("wrong") == 400
    limiter.reset()
    assert guess("password") == 429


def test_email_change_guesses_share_the_same_budget(client):
    tok = _login(client, password="password").get_json()["token"]
    for _ in range(login_attempts.REAUTH.threshold):
        r = client.put("/api/v1/users/self",
                       json={"email": "n@o.com", "currentPassword": "wrong"},
                       headers={"Authorization": tok})
        assert r.status_code == 400
    limiter.reset()
    r = client.put("/api/v1/users/self",
                   json={"email": "n@o.com", "currentPassword": "password"},
                   headers={"Authorization": tok})
    assert r.status_code == 429
    r = client.put("/api/v1/users/change-password",
                   json={"current": "password", "new": "new-password-1"},
                   headers={"Authorization": tok})
    assert r.status_code == 429


def test_prune_drops_stale_rows_keeps_lockouts_and_caps_the_table(app, monkeypatch):
    with app.app_context():
        now = login_attempts._now()
        old = now - timedelta(days=2)
        db.session.add_all([
            VaultAttempt(scope_key="login:acct:stale", failures=3, last_failed_at=old),
            VaultAttempt(scope_key="login:acct:locked", failures=30, last_failed_at=old,
                         locked_until=now + timedelta(minutes=5)),
            VaultAttempt(scope_key="user:vault-row", failures=3, last_failed_at=old),
        ] + [VaultAttempt(scope_key=f"login:addr:{i}", failures=1,
                          last_failed_at=now - timedelta(seconds=10 - i))
             for i in range(5)])
        db.session.commit()
        monkeypatch.setattr(login_attempts, "_MAX_ROWS", 3)
        login_attempts.prune(now)
        db.session.commit()
        keys = {r.scope_key for r in db.session.query(VaultAttempt).all()}
    # stale gone; the lockout and the vault's own row kept; the cap removed the
    # oldest unlocked login rows (addr:0, addr:1, addr:2).
    assert keys == {"login:acct:locked", "user:vault-row", "login:addr:3", "login:addr:4"}


def test_rows_hold_no_email_or_address(client):
    _login(client, "secret.person@o.com", addr="192.0.2.44")
    with client.application.app_context():
        keys = [r.scope_key for r in db.session.query(VaultAttempt).all()]
    assert keys and not any("secret" in k or "192.0.2.44" in k for k in keys)


def test_a_broken_counter_does_not_drop_a_name_change(client, monkeypatch):
    """The fail-open path rolls the session back: a change made before the lock
    check would vanish while the request still answers 200."""
    tok = _login(client, password="password").get_json()["token"]

    def boom(*_a, **_k):
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    monkeypatch.setattr(login_attempts, "is_locked", boom)
    r = client.put("/api/v1/users/self",
                   json={"name": "Renamed", "email": "n@o.com", "currentPassword": "password"},
                   headers={"Authorization": tok})
    assert r.status_code == 200
    assert r.get_json()["item"]["name"] == "Renamed"
    assert r.get_json()["item"]["email"] == "n@o.com"
