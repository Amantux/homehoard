"""Every outbound notifier send is bounded by a hard per-send deadline.

Apprise notify() does blocking network I/O with no per-call timeout, so a
black-holed endpoint used to pin the request thread (and its gunicorn worker)
indefinitely. send_to_notifiers and the notifiers Test button now run each send
through _send_with_timeout: a send that outlives SEND_TIMEOUT_SECONDS is
recorded as a distinct "timeout" result (endpoint: a 400) and the loop moves
on. These tests keep that honest with injected senders and a fake apprise —
no network, no real Apprise needed, no leaked threads.
"""
import sys
import threading
from types import SimpleNamespace

import pytest

import app.api.notifiers as notifiers_api
import app.services.notify as notify

# A token-only scheme: url_is_safe accepts it without DNS, so tests stay offline.
SAFE_URL = "tgram://token/chat"


# ---- _send_with_timeout -----------------------------------------------------

def test_sender_result_passes_through_untouched():
    assert notify._send_with_timeout(lambda u, t, b: True,
                                     SAFE_URL, "t", "b", 5) is True
    assert notify._send_with_timeout(lambda u, t, b: False,
                                     SAFE_URL, "t", "b", 5) is False


def test_sender_exception_is_reraised_on_the_calling_thread():
    """Matches today's direct send(...) call: the default sender never raises,
    but an injected one might, and its caller must still see the exception."""
    def boom(url, title, body):
        raise ConnectionError("nope")

    with pytest.raises(ConnectionError):
        notify._send_with_timeout(boom, SAFE_URL, "t", "b", 5)


def test_send_runs_on_a_daemon_thread():
    """The worker must be a daemon so a hung send can never delay container
    shutdown/restart (a non-daemon thread would hold the interpreter open)."""
    entered = threading.Event()
    release = threading.Event()
    seen = {}

    def slow_sender(url, title, body):
        seen["thread"] = threading.current_thread()
        entered.set()
        release.wait(5)
        return True

    outcome = {}

    def _call():
        outcome["result"] = notify._send_with_timeout(
            slow_sender, SAFE_URL, "t", "b", 10)

    caller = threading.Thread(target=_call)
    caller.start()
    try:
        assert entered.wait(5), "sender never ran"
        worker = seen["thread"]
        assert worker in threading.enumerate(), "worker is not running"
        assert worker.daemon is True
    finally:
        release.set()
        caller.join(5)
    assert outcome["result"] is True


# ---- send_to_notifiers ------------------------------------------------------

def test_send_past_the_deadline_is_recorded_as_timeout(monkeypatch):
    monkeypatch.setattr(notify, "SEND_TIMEOUT_SECONDS", 0.15)
    release = threading.Event()

    def hung(url, title, body):
        release.wait(5)
        return True

    results = notify.send_to_notifiers(
        [SimpleNamespace(id="hung", url=SAFE_URL)],
        title="t", body="b", sender=hung)
    try:
        assert results == [{"id": "hung", "ok": False, "error": "timeout"}]
    finally:
        release.set()


def test_timeout_does_not_stop_later_notifiers_and_other_results_stand(monkeypatch):
    monkeypatch.setattr(notify, "SEND_TIMEOUT_SECONDS", 0.15)
    release = threading.Event()
    attempted = []

    def sender(url, title, body):
        attempted.append(url)
        if url.startswith("tgram://hang"):
            release.wait(5)
            return True
        return url != "tgram://fail/chat"

    notifiers = [
        SimpleNamespace(id="hang", url="tgram://hang/chat"),
        SimpleNamespace(id="ok", url="tgram://ok/chat"),
        SimpleNamespace(id="blocked", url="http://127.0.0.1/x"),  # loopback
        SimpleNamespace(id="fail", url="tgram://fail/chat"),
    ]
    results = notify.send_to_notifiers(notifiers, title="t", body="b",
                                       sender=sender)
    try:
        by_id = {r["id"]: r for r in results}
        assert by_id["hang"] == {"id": "hang", "ok": False,
                                 "error": "timeout"}
        assert by_id["ok"] == {"id": "ok", "ok": True, "error": None}
        assert by_id["blocked"] == {"id": "blocked", "ok": False,
                                    "error": "blocked"}
        assert by_id["fail"] == {"id": "fail", "ok": False,
                                 "error": "send failed"}
        # The blocked URL never reached the sender; everything after the
        # timed-out one was still attempted, in order.
        assert attempted == ["tgram://hang/chat", "tgram://ok/chat",
                             "tgram://fail/chat"]
    finally:
        release.set()


# ---- POST /notifiers/test ---------------------------------------------------

def test_test_button_returns_instead_of_hanging_on_a_dead_endpoint(
        monkeypatch, auth_client):
    """The Test button shares the dispatch deadline: a notify() that never
    answers must still yield the existing 400 within a couple of seconds."""
    entered = threading.Event()
    release = threading.Event()

    class _FakeApprise:
        def add(self, url):
            return True

        def notify(self, **kwargs):
            entered.set()
            release.wait(5)
            return False

    # Works whether or not real apprise is installed: the import inside the
    # route resolves through sys.modules first.
    monkeypatch.setitem(sys.modules, "apprise",
                        SimpleNamespace(Apprise=_FakeApprise))
    # The route binds the constant in its own module namespace.
    monkeypatch.setattr(notifiers_api, "SEND_TIMEOUT_SECONDS", 0.15)

    outcome = {}

    def _post():
        outcome["resp"] = auth_client.post("/api/v1/notifiers/test",
                                           json={"url": SAFE_URL})

    caller = threading.Thread(target=_post)
    caller.start()
    try:
        assert entered.wait(5), "fake notify() never ran"
        caller.join(3)  # deadline is 0.15s; a hung send must not hang the route
        assert not caller.is_alive(), "test route hung past the deadline"
        assert outcome["resp"].status_code == 400
        assert outcome["resp"].get_json() == {"error": "notify failed"}
    finally:
        release.set()
        caller.join(5)


def test_test_button_still_rejects_empty_and_unsafe_urls(auth_client):
    r = auth_client.post("/api/v1/notifiers/test", json={})
    assert r.status_code == 422 and r.get_json() == {"error": "url required"}
    r = auth_client.post("/api/v1/notifiers/test", json={"url": ""})
    assert r.status_code == 422 and r.get_json() == {"error": "url required"}
    r = auth_client.post("/api/v1/notifiers/test",
                        json={"url": "http://127.0.0.1/x"})
    assert r.status_code == 422
    assert r.get_json() == {"error": "notifier URL is not allowed"}


def test_test_button_falls_back_when_apprise_is_missing(monkeypatch,
                                                       auth_client):
    """A None entry in sys.modules makes `import apprise` raise ImportError —
    the fallback path (validate the URL shape, accept plausible ones) is
    unchanged by the bounded-send work."""
    monkeypatch.setitem(sys.modules, "apprise", None)
    # "://" present → accepted without sending.
    r = auth_client.post("/api/v1/notifiers/test", json={"url": SAFE_URL})
    assert r.status_code == 204
    # "://" absent → refused. (tgram:/chat passes url_is_safe: tgram is a
    # token-only scheme, so its authority is never resolved.)
    r = auth_client.post("/api/v1/notifiers/test", json={"url": "tgram:/chat"})
    assert r.status_code == 400
    assert r.get_json() == {"error": "invalid url"}