"""Notifier delivery contract: every send is bounded by SEND_TIMEOUT_SECONDS,
never raises, and failures reach callers as short sanitized reasons —
exception type + URL scheme only — that never echo the URL, whose authority is
the provider token. (The SSRF guard and dispatch-endpoint behaviour live in
test_notifier_dispatch.py.)"""
import logging
import socket
import sys
import threading
import time
from types import SimpleNamespace

import app.services.notify as notify_mod
from app.services.notify import _apprise_send, send_to_notifiers


def _fake_public_dns(monkeypatch):
    """Make host-addressed URLs pass the SSRF guard without real DNS."""
    def _fake(host, *a, **k):
        return [(socket.AF_INET, None, None, "", ("93.184.216.34", 0))]
    monkeypatch.setattr(socket, "getaddrinfo", _fake)


def _one(url):
    return [SimpleNamespace(id="n1", url=url)]


# ---- sanitized reasons from injected senders --------------------------------

def test_sender_timeout_error_yields_sanitized_reason():
    def hang(url, title, body):
        raise TimeoutError("gave up waiting on the endpoint")

    results = send_to_notifiers(_one("tgram://tok/chat"),
                                title="t", body="b", sender=hang)
    assert results == [{"id": "n1", "ok": False, "error": "Timeout (tgram)"}]


def test_sender_connection_error_yields_sanitized_reason(monkeypatch):
    _fake_public_dns(monkeypatch)

    def refuse(url, title, body):
        raise ConnectionError("upstream refused the connection")

    results = send_to_notifiers(_one("https://hooks.example.com/abc"),
                                title="t", body="b", sender=refuse)
    assert results == [{"id": "n1", "ok": False,
                        "error": "ConnectionError (https)"}]


def test_one_raising_sender_does_not_sink_the_others():
    """The never-raise contract: a dead notifier can't break the others."""
    calls = []

    def flaky(url, title, body):
        calls.append(url)
        if url.endswith("tok1/chat"):
            raise ConnectionError("boom")
        return True

    notifiers = [SimpleNamespace(id="a", url="tgram://tok1/chat"),
                 SimpleNamespace(id="b", url="tgram://tok2/chat")]
    results = send_to_notifiers(notifiers, title="t", body="b", sender=flaky)
    assert results[0] == {"id": "a", "ok": False,
                          "error": "ConnectionError (tgram)"}
    assert results[1] == {"id": "b", "ok": True, "error": None}
    assert len(calls) == 2


def test_bool_sender_contract_is_preserved():
    """Simple bool-returning senders (the injectable test seam) still work."""
    notifiers = [SimpleNamespace(id="a", url="tgram://tok1/chat"),
                 SimpleNamespace(id="b", url="tgram://tok2/chat")]
    results = send_to_notifiers(
        notifiers, title="t", body="b",
        sender=lambda u, t, bd: u.endswith("tok2/chat"))
    assert results[0] == {"id": "a", "ok": False, "error": "send failed"}
    assert results[1] == {"id": "b", "ok": True, "error": None}


# ---- the URL (token) never leaks into a reason ------------------------------

def test_sentinel_token_never_appears_in_returned_error_or_logs(
        monkeypatch, caplog):
    secret = "example-placeholder-sentinel"
    url = f"tgram://123456:{secret}@example/987654"

    # (a) an injected sender whose exception message echoes the URL back
    def echo(url_, title, body):
        raise ConnectionError(f"upstream refused {url_}")

    results = send_to_notifiers(_one(url), title="t", body="b", sender=echo)
    assert results[0]["error"] == "ConnectionError (tgram)"
    assert secret not in results[0]["error"]

    # (b) the default sender with a fake Apprise that raises the same way
    class _Boom:
        def __init__(self):
            self.url = None

        def add(self, url_):
            self.url = url_
            return True

        def notify(self, **kw):
            raise ConnectionError(f"upstream refused {self.url}")

    monkeypatch.setitem(sys.modules, "apprise", SimpleNamespace(Apprise=_Boom))
    with caplog.at_level(logging.WARNING, logger="homehoard.notify"):
        ok, error = _apprise_send(url, "t", "b")
    assert ok is False and error == "ConnectionError (tgram)"
    assert secret not in error
    for record in caplog.records:
        assert secret not in record.getMessage()


def test_sanitized_reason_is_type_and_scheme_only():
    error = notify_mod._sanitized_error(
        ConnectionError("boom"), "https://example.com/p/q?x=1")
    assert error == "ConnectionError (https)"
    for leak in ("example.com", "boom", "private"):
        assert leak not in error


def test_sanitized_reason_is_capped():
    error = notify_mod._sanitized_error(ValueError("x"), "z" * 500 + "://h/t")
    assert len(error) < 200


# ---- Apprise absent / hung --------------------------------------------------

def test_apprise_absent_returns_false_without_raising(monkeypatch):
    monkeypatch.setitem(sys.modules, "apprise", None)  # import → ImportError
    ok, error = _apprise_send("tgram://tok/chat", "t", "b")
    assert ok is False
    assert error == "send failed"
    # the same holds through the loop with the default sender
    results = send_to_notifiers(_one("tgram://tok/chat"), title="t", body="b")
    assert results == [{"id": "n1", "ok": False, "error": "send failed"}]


def test_hung_send_is_bounded_and_never_raises(monkeypatch):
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
        ok, error = _apprise_send("tgram://tok/chat", "t", "b")
    finally:
        release.set()  # let the abandoned worker finish; nothing joins it
    elapsed = time.monotonic() - started
    assert ok is False
    assert error == "Timeout (tgram)"
    # Bounded by the timeout, not by the worker: a shutdown(wait=True)
    # regression would block until the worker's 5s self-release.
    assert elapsed < 3