"""Notifiers used to be CRUD-only — nothing ever sent. POST /notifiers/dispatch
builds the current alert digest and sends it to the group's active notifiers
(meant to be driven by an HA automation, since the add-on has no scheduler).
Every URL is re-validated at send time (SSRF), and the digest logic is shared
with the HA summary sensor.
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.extensions import db
from app.models import Group, Item, MaintenanceEntry, Notifier
from app.services.alerts import alert_digest
from app.services.notify import send_to_notifiers, url_is_safe


# ---- digest (shared policy) ------------------------------------------------

def test_alert_digest_collects_the_three_alert_kinds(auth_client, app):
    now = datetime(2026, 8, 8, 12, 0, 0)
    with app.app_context():
        gid = db.session.query(Group).first().id
        db.session.add(Item(name="Ladder", group_id=gid, checked_out=True,
                            checked_out_to="Bob",
                            checkout_due=now - timedelta(days=2)))
        db.session.add(Item(name="Laptop", group_id=gid,
                            warranty_expires=now + timedelta(days=10)))
        drill = Item(name="Drill", group_id=gid)
        db.session.add(drill)
        db.session.flush()
        db.session.add(MaintenanceEntry(name="Oil change", item_id=drill.id,
                                        scheduled_date=now - timedelta(days=5)))
        db.session.commit()
        digest = alert_digest(gid, now=now)
    assert digest["counts"] == {"overdueCheckouts": 1,
                                "checkoutDueSoon": 0,
                                "warrantyExpiringSoon": 1,
                                "expiringSoon": 0,
                                "maintenanceOverdue": 1,
                                "restock": 0}
    assert digest["isEmpty"] is False
    assert "Ladder" in digest["text"] and "Oil change" in digest["text"]


def test_alert_digest_is_empty_with_nothing_due(auth_client, app):
    with app.app_context():
        gid = db.session.query(Group).first().id
        db.session.add(Item(name="Mug", group_id=gid))  # no warranty/checkout
        db.session.commit()
        digest = alert_digest(gid)
    assert digest["isEmpty"] is True and digest["counts"]["overdueCheckouts"] == 0


# ---- SSRF guard at send time (mutation-checkable) --------------------------

def test_send_refuses_internal_urls_and_never_calls_the_sender():
    calls = []
    notifiers = [SimpleNamespace(id="a", url="http://169.254.169.254/latest"),
                 SimpleNamespace(id="b", url="tgram://token/123456")]
    results = send_to_notifiers(notifiers, title="t", body="b",
                                sender=lambda u, t, bd: calls.append(u) or True)
    by_id = {r["id"]: r for r in results}
    assert by_id["a"]["ok"] is False and by_id["a"]["error"] == "blocked"
    assert by_id["b"]["ok"] is True
    # the blocked URL was never handed to the sender
    assert "http://169.254.169.254/latest" not in calls
    assert calls == ["tgram://token/123456"]


def test_url_is_safe_blocks_metadata_allows_provider_scheme():
    assert url_is_safe("http://169.254.169.254/") is False
    assert url_is_safe("http://127.0.0.1:8080/hook") is False
    assert url_is_safe("tgram://bottoken/chatid") is True


# ---- endpoint --------------------------------------------------------------

def _add_notifier(app, gid, user_id, url="tgram://tok/chat"):
    with app.app_context():
        n = Notifier(name="phone", url=url, is_active=True,
                     group_id=gid, user_id=user_id)
        db.session.add(n)
        db.session.commit()
        return n.id


def _ids(app):
    with app.app_context():
        g = db.session.query(Group).first()
        from app.models import User
        u = db.session.query(User).first()
        return g.id, u.id


def test_dispatch_skips_when_no_alerts(auth_client, app):
    gid, uid = _ids(app)
    _add_notifier(app, gid, uid)
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200
    body = r.get_json()
    assert body["sent"] == 0 and body["skipped"] == "no alerts"


def test_dispatch_force_attempts_send_even_when_empty(auth_client, app):
    gid, uid = _ids(app)
    _add_notifier(app, gid, uid)
    r = auth_client.post("/api/v1/notifiers/dispatch?force=1")
    body = r.get_json()
    # apprise isn't installed in tests, so ok=False, but a send was ATTEMPTED
    # for the safe URL (proves the pipeline reaches the sender).
    assert body["attempted"] == 1
    assert body["results"][0]["error"] == "send failed"  # not "blocked"


def test_dispatch_only_sends_to_the_callers_group(auth_client, app, client):
    # User A (auth_client) has a notifier in group A.
    gid_a, uid_a = _ids(app)
    _add_notifier(app, gid_a, uid_a)

    # User B registers → own group; dispatches → no notifiers in B's group.
    client.post("/api/v1/users/register",
                json={"email": "b@b.com", "password": "password", "name": "B"})
    tok = client.post("/api/v1/users/login",
                      json={"username": "b@b.com", "password": "password"}
                      ).get_json()["token"]
    client.environ_base["HTTP_AUTHORIZATION"] = tok
    r = client.post("/api/v1/notifiers/dispatch?force=1")
    assert r.get_json()["attempted"] == 0, "leaked another group's notifier"


# ---- SSRF: host-addressed provider schemes must be resolved, not trusted -----

def test_host_addressed_provider_scheme_is_resolved_not_trusted(monkeypatch):
    """gotify/mmost/rocket/… take an operator-chosen HOST but aren't http-family.
    The guard must resolve them too, or an internal gotify box is reachable."""
    import socket
    import app.services.notify as notify

    # An unresolvable host (.invalid never resolves) must be refused, proving the
    # scheme is host-checked now instead of blindly trusted.
    assert notify.url_is_safe("gotify://intranet.invalid/AtokenX") is False

    # Resolves to a private IP → blocked; to a public IP → allowed. Deterministic
    # without real DNS.
    def _fake(host, *a, **k):
        ip = "10.0.0.5" if host == "internal-gotify" else "93.184.216.34"
        return [(socket.AF_INET, None, None, "", (ip, 0))]
    monkeypatch.setattr(socket, "getaddrinfo", _fake)
    assert notify.url_is_safe("gotify://internal-gotify/tok") is False
    assert notify.url_is_safe("gotify://public-gotify/tok") is True
    # a genuine token-only scheme still skips resolution (its "host" is a token)
    assert notify.url_is_safe("tgram://bottoken/chatid") is True


def test_force_requires_owner_but_normal_dispatch_does_not(auth_client, app):
    """`?force=1` is the send-regardless amplification lever → owner-only. The
    normal alert-driven dispatch (what the HA automation calls) stays open."""
    from app.models import User
    with app.app_context():
        db.session.query(User).first().is_owner = False
        db.session.commit()
    # non-owner: force refused ...
    assert auth_client.post("/api/v1/notifiers/dispatch?force=1").status_code == 403
    # ... but a normal dispatch still works (no alerts → skipped, not 403)
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200 and r.get_json()["skipped"] == "no alerts"


def test_apprise_failure_is_logged_without_the_url(monkeypatch, caplog):
    """A failing Apprise send used to be swallowed silently. It must now log one
    warning naming the exception type and scheme — and never the URL, whose
    authority is the provider secret (str(exc) can echo it, so not that either)."""
    import logging
    import sys

    from app.services.notify import _apprise_send

    secret_url = "tgram://123456:SECRET-BOT-TOKEN@example/987654"

    class _Boom:
        def add(self, url):
            return True

        def notify(self, **kw):
            raise ConnectionError(f"upstream refused {secret_url}")

    monkeypatch.setitem(sys.modules, "apprise", SimpleNamespace(Apprise=_Boom))
    with caplog.at_level(logging.WARNING, logger="homehoard.notify"):
        ok, error = _apprise_send(secret_url, "t", "b")
    assert ok is False
    # the returned reason is sanitized the same way: type + scheme only
    assert error == "ConnectionError (tgram)"
    assert "SECRET-BOT-TOKEN" not in error and "123456" not in error

    records = [r for r in caplog.records if r.name == "homehoard.notify"]
    assert len(records) == 1
    msg = records[0].getMessage()
    assert "ConnectionError" in msg and "tgram" in msg
    assert "SECRET-BOT-TOKEN" not in msg and "123456" not in msg


import pytest as _pytest  # noqa: E402


@_pytest.mark.parametrize("url", [
    "discord://a/b, json://127.0.0.1:8123/",        # second target after a comma
    "discord://a/b json://127.0.0.1:8123/",         # ... or after a space
    "discord://a/b\njson://127.0.0.1/",
    "mailto://u:p@8.8.8.8?smtp=127.0.0.1",          # host override in the query
    "mailtos://u:p@example.com?SERVER=10.0.0.5",
    "file:///etc/passwd",                            # scheme not on the allowlist
    "gopher://example.com/",
])
def test_url_is_safe_refuses_hidden_targets_and_unlisted_schemes(url):
    assert url_is_safe(url) is False


def test_url_is_safe_still_accepts_plain_provider_urls():
    assert url_is_safe("discord://id/token") is True


# ---- persisted delivery state (dispatch_alerts read-modify-writes each row) --

def _delivery_state(app, nid):
    with app.app_context():
        n = db.session.query(Notifier).filter_by(id=nid).first()
        return (n.last_sent_at, n.last_ok, n.last_error,
                n.consecutive_failures)


def _fail_sends(monkeypatch, error="ConnectionError (tgram)"):
    """Make every send fail with a fixed sanitized reason. The endpoint's
    seam into the sender: send_to_notifiers resolves _apprise_send at call
    time, so patching the module attribute is enough."""
    import app.services.notify as notify_mod
    monkeypatch.setattr(
        notify_mod, "_apprise_send",
        lambda url, title, body: (False, error))


def test_dispatch_failure_records_state_and_increments_failures(
        auth_client, app, monkeypatch):
    gid, uid = _ids(app)
    nid = _add_notifier(app, gid, uid)
    _fail_sends(monkeypatch)
    r = auth_client.post("/api/v1/notifiers/dispatch?force=1")
    assert r.status_code == 200
    sent_at, last_ok, last_error, fails = _delivery_state(app, nid)
    assert last_ok is False
    assert last_error == "ConnectionError (tgram)"
    assert fails == 1
    assert sent_at is not None
    # A second failing dispatch increments again (NULL counts as 0 on first).
    auth_client.post("/api/v1/notifiers/dispatch?force=1")
    assert _delivery_state(app, nid)[3] == 2


def test_dispatch_success_resets_failures_and_clears_error(
        auth_client, app, monkeypatch):
    import app.services.notify as notify_mod
    gid, uid = _ids(app)
    nid = _add_notifier(app, gid, uid)
    _fail_sends(monkeypatch)
    auth_client.post("/api/v1/notifiers/dispatch?force=1")
    assert _delivery_state(app, nid)[3] == 1
    # ... then a success clears the error and resets the counter to 0.
    monkeypatch.setattr(notify_mod, "_apprise_send",
                        lambda url, title, body: (True, None))
    r = auth_client.post("/api/v1/notifiers/dispatch?force=1")
    assert r.get_json()["sent"] == 1
    sent_at, last_ok, last_error, fails = _delivery_state(app, nid)
    assert last_ok is True and last_error is None and fails == 0
    assert sent_at is not None


def test_dispatch_hung_sender_returns_prompt_response_and_records_timeout(
        auth_client, app, monkeypatch):
    """The bounded-send contract must hold all the way up to HTTP: a notifier
    endpoint that hangs past the timeout still yields a prompt dispatch
    response, and the row records the timeout as an ordinary failure."""
    import sys
    import threading
    import time

    import app.services.notify as notify_mod

    release = threading.Event()

    class _Hang:
        def add(self, url):
            return True

        def notify(self, **kw):
            release.wait(timeout=5)  # self-releases even if the test aborts
            return True

    gid, uid = _ids(app)
    nid = _add_notifier(app, gid, uid)
    monkeypatch.setitem(sys.modules, "apprise", SimpleNamespace(Apprise=_Hang))
    monkeypatch.setattr(notify_mod, "SEND_TIMEOUT_SECONDS", 0.2)
    started = time.monotonic()
    try:
        r = auth_client.post("/api/v1/notifiers/dispatch?force=1")
    finally:
        release.set()  # let the abandoned worker finish; nothing joins it
    elapsed = time.monotonic() - started
    assert r.status_code == 200
    # Bounded by the timeout, not by the worker: a dispatch that stalled on
    # the hung send would take >=5s (the worker's self-release).
    assert elapsed < 3
    _, last_ok, last_error, fails = _delivery_state(app, nid)
    assert last_ok is False
    assert last_error == "Timeout (tgram)"
    assert fails == 1


def test_dispatch_stored_error_never_contains_the_url_secret(
        auth_client, app, monkeypatch):
    """The stored last_error is the sanitized reason — a sender whose
    exception message echoes the URL back must not plant the provider token
    in the row."""
    import app.services.notify as notify_mod

    secret = "example-placeholder-sentinel"
    gid, uid = _ids(app)
    nid = _add_notifier(app, gid, uid,
                        url=f"tgram://123456:{secret}@example/987654")

    def echo(url, title, body):
        raise ConnectionError(f"upstream refused {url}")

    monkeypatch.setattr(notify_mod, "_apprise_send", echo)
    auth_client.post("/api/v1/notifiers/dispatch?force=1")
    _, last_ok, last_error, fails = _delivery_state(app, nid)
    assert last_ok is False and fails == 1
    assert last_error == "ConnectionError (tgram)"
    assert secret not in (last_error or "")


def test_dispatch_blocked_url_records_blocked_like_any_failure(
        auth_client, app, monkeypatch):
    """A URL the SSRF guard refuses at send time (it can reach the DB via
    config/env, bypassing the API's save-time check) is recorded as a
    failure with 'blocked' — and the sender is never called for it."""
    import app.services.notify as notify_mod

    calls = []
    monkeypatch.setattr(
        notify_mod, "_apprise_send",
        lambda url, title, body: calls.append(url) or (True, None))
    gid, uid = _ids(app)
    nid = _add_notifier(app, gid, uid, url="http://169.254.169.254/latest")
    r = auth_client.post("/api/v1/notifiers/dispatch?force=1")
    assert r.get_json()["results"][0]["error"] == "blocked"
    assert calls == []
    sent_at, last_ok, last_error, fails = _delivery_state(app, nid)
    assert last_ok is False and last_error == "blocked" and fails == 1
    assert sent_at is not None


# ---- delivery state as seen through GET /notifiers (notifier_out) -----------

def _listed_notifier(auth_client, nid):
    body = auth_client.get("/api/v1/notifiers").get_json()
    return next(n for n in body if n["id"] == nid)


def test_list_notifiers_exposes_delivery_state(auth_client, app, monkeypatch):
    """GET /notifiers carries the persisted delivery state: the failure
    values after a failed dispatch, then the success values (error cleared,
    counter reset to 0 — zero, not null, once anything has been sent)."""
    import app.services.notify as notify_mod
    gid, uid = _ids(app)
    nid = _add_notifier(app, gid, uid)
    _fail_sends(monkeypatch)
    auth_client.post("/api/v1/notifiers/dispatch?force=1")

    listed = _listed_notifier(auth_client, nid)
    assert listed["lastSentAt"] is not None
    assert listed["lastSentAt"].endswith("+00:00")  # explicit-offset contract
    assert listed["lastOk"] is False
    assert listed["lastError"] == "ConnectionError (tgram)"
    assert listed["consecutiveFailures"] == 1

    # A successful send clears the error and resets the counter.
    monkeypatch.setattr(notify_mod, "_apprise_send",
                        lambda url, title, body: (True, None))
    auth_client.post("/api/v1/notifiers/dispatch?force=1")
    listed = _listed_notifier(auth_client, nid)
    assert listed["lastOk"] is True
    assert listed["lastError"] is None
    assert listed["consecutiveFailures"] == 0
    assert listed["lastSentAt"] is not None


def test_list_notifiers_delivery_keys_null_for_never_sent(auth_client):
    """A notifier that has never sent shows the four keys present and null —
    NULL means 'no delivery recorded yet', not 0/False. The change is
    additive: the pre-existing keys keep their values."""
    created = auth_client.post(
        "/api/v1/notifiers", json={"name": "fresh", "url": "tgram://tok/chat"}
    ).get_json()
    listed = _listed_notifier(auth_client, created["id"])
    assert listed["lastSentAt"] is None
    assert listed["lastOk"] is None
    assert listed["lastError"] is None
    assert listed["consecutiveFailures"] is None
    # Additive only: existing keys unchanged.
    assert listed["name"] == "fresh"
    assert listed["url"] == "tgram://tok/chat"
    assert listed["isActive"] is True
    for key in ("id", "groupId", "userId", "createdAt", "updatedAt"):
        assert key in listed

