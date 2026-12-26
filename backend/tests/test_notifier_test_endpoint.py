"""POST /notifiers/test reports validated-vs-delivered honestly.

It used to answer 204 for any '://' URL when Apprise wasn't installed —
reading as success although nothing had ever been delivered — and a bare
400 {'error': 'notify failed'} when a send failed. Now every processed URL
gets 200 + {'delivered', 'validated'}: 'validated' means the URL passed the
scheme/SSRF guard, 'delivered' is True only when a send actually succeeded,
and a failed attempt carries a sanitized error reason (exception type + URL
scheme only). Delivery reuses the service's bounded sender, so a dead or
hung notifier can never raise out of the endpoint or stall the request.
(The SSRF guard itself lives in test_security.py; dispatch in
test_notifier_dispatch.py; the sender's contract in test_notify_delivery.py.)

apprise is an optional dependency and is NOT in backend/requirements.txt,
so tests pin both worlds explicitly via sys.modules rather than relying on
whatever the environment happens to have installed.
"""
import sys
import threading
import time
from types import SimpleNamespace

import app.services.notify as notify_mod

TEST_URL = "tgram://tok/chat"  # token-only scheme: passes the SSRF guard
                               # without any DNS resolution


def _post_test(client, url):
    return client.post("/api/v1/notifiers/test", json={"url": url})


# ---- Apprise absent: validated, but NOT delivered ----------------------------

def test_no_apprise_reports_validated_not_delivered(auth_client, monkeypatch):
    """The old 204-for-any-'://' response read as delivery success although
    no send was ever possible. Now: 200 + delivered=False, validated=True."""
    monkeypatch.setitem(sys.modules, "apprise", None)  # import → ImportError
    r = _post_test(auth_client, TEST_URL)
    assert r.status_code == 200
    body = r.get_json()
    assert body["delivered"] is False
    assert body["validated"] is True
    assert "error" not in body  # nothing failed — delivery was never possible


def test_no_apprise_rejects_url_without_scheme_separator(auth_client,
                                                         monkeypatch):
    """'tgram:tok/chat' passes the SSRF guard (token-only scheme) but is not
    a notifier-URL shape: the endpoint still answers 400, as before."""
    monkeypatch.setitem(sys.modules, "apprise", None)
    r = _post_test(auth_client, "tgram:tok/chat")
    assert r.status_code == 400
    assert r.get_json()["error"] == "invalid url"


def test_blocked_url_is_rejected_before_anything_else(auth_client,
                                                      monkeypatch):
    """The SSRF guard keeps its 422 regardless of Apprise presence — and
    regardless of the '://' gate (a blocked URL is checked first)."""
    monkeypatch.setitem(sys.modules, "apprise", None)
    r = _post_test(auth_client, "http://169.254.169.254/latest/meta-data/")
    assert r.status_code == 422
    assert r.get_json()["error"] == "notifier URL is not allowed"


# ---- Apprise present: delivered reflects the actual send ---------------------

def _fake_apprise(monkeypatch, notify_result=True):
    """Pin a fake apprise module: Apprise().add() always accepts, notify()
    returns (or the test arranges otherwise). Satisfies both the endpoint's
    presence check and the service sender's Apprise() call."""
    class _Ap:
        def add(self, url):
            return True

        def notify(self, **kw):
            if isinstance(notify_result, Exception):
                raise notify_result
            return notify_result

    monkeypatch.setitem(sys.modules, "apprise", SimpleNamespace(Apprise=_Ap))


def test_apprise_success_reports_delivered(auth_client, monkeypatch):
    _fake_apprise(monkeypatch, notify_result=True)
    r = _post_test(auth_client, TEST_URL)
    assert r.status_code == 200
    assert r.get_json() == {"delivered": True, "validated": True}


def test_apprise_rejection_reports_not_delivered(auth_client, monkeypatch):
    """Apprise accepted the URL but the send returned False: reality (200,
    delivered=False) replaces the old 400 {'error': 'notify failed'}."""
    _fake_apprise(monkeypatch, notify_result=False)
    r = _post_test(auth_client, TEST_URL)
    assert r.status_code == 200
    body = r.get_json()
    assert body["delivered"] is False
    assert body["validated"] is True
    assert body["error"] == "send failed"


def test_dead_notifier_reports_sanitized_failure_and_never_raises(
        auth_client, monkeypatch):
    """A notifier that explodes (echoing the URL back in its exception)
    yields a prompt 200 with the sanitized reason — the provider token in
    the URL must not appear in the response."""
    secret = "example-placeholder-sentinel"
    url = f"tgram://123456:{secret}@example/987654"

    class _Boom:
        def __init__(self):
            self.url = None

        def add(self, url_):
            self.url = url_
            return True

        def notify(self, **kw):
            raise ConnectionError(f"upstream refused {self.url}")

    monkeypatch.setitem(sys.modules, "apprise", SimpleNamespace(Apprise=_Boom))
    r = _post_test(auth_client, url)
    assert r.status_code == 200  # never raises on a dead notifier
    body = r.get_json()
    assert body["delivered"] is False
    assert body["validated"] is True
    assert body["error"] == "ConnectionError (tgram)"
    assert secret not in r.get_data(as_text=True)


def test_hung_notifier_times_out_promptly(auth_client, monkeypatch):
    """The endpoint inherits the sender's timeout bound: a hung notifier
    produces a prompt 200 with delivered=False instead of a stuck request
    (the old inline Apprise call had no bound at all)."""
    release = threading.Event()

    class _Hang:
        def add(self, url):
            return True

        def notify(self, **kw):
            release.wait(timeout=5)  # self-releases even if the test aborts
            return True

    monkeypatch.setitem(sys.modules, "apprise", SimpleNamespace(Apprise=_Hang))
    monkeypatch.setattr(notify_mod, "SEND_TIMEOUT_SECONDS", 0.2)
    started = time.monotonic()
    try:
        r = _post_test(auth_client, TEST_URL)
    finally:
        release.set()  # let the abandoned worker finish; nothing joins it
    elapsed = time.monotonic() - started
    assert r.status_code == 200
    # Bounded by the timeout, not by the worker's 5s self-release.
    assert elapsed < 3
    body = r.get_json()
    assert body["delivered"] is False
    assert body["error"] == "Timeout (tgram)"