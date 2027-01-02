"""Every outbound notifier send is bounded by a hard per-send deadline.

Apprise's notify() does blocking network I/O with no per-call timeout, so a
black-holed endpoint used to pin the request thread (and its gunicorn worker)
indefinitely. send_to_notifiers and the notifiers Test button now run each send
through _send_with_timeout: a send that outlives SEND_TIMEOUT_SECONDS is
recorded as a distinct "timeout" result (Test button: a 400) and the loop moves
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
    """Matches a direct send(...) call: the default sender never raises, but an
    injected one might, and its caller must still see the exception."""
    def boom(url, title, body):
        raise ConnectionError("nope")

    with pytest.raises(ConnectionError):
        notify._send_with_timeout(boom, SAFE_URL, "t", "b", 5)


def test_past_the_deadline_returns_the_timeout_sentinel():
    """The sentinel is a distinct object: neither the sender's True nor False,
    so no result can be confused with a timeout."""
    release = threading.Event()

    def hung(url, title, body):
        release.wait(5)
        return True

    try:
        assert notify._send_with_timeout(hung, SAFE_URL, "t", "b",
                                         0.15) is notify._TIMEOUT
    finally:
        release.set()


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
        if url == "tgram://hang/chat":
            release.wait(5)
            return True
        return url != "tgram://fail/chat"

    notifiers = [
        SimpleNamespace(id="hang", url="tgram://hang/chat"),
        SimpleNamespace(id="ok", url="tgram://ok/chat"),
        SimpleNamespace(id="blocked", url="http://127.0.0.1/x"),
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

    # Works whether or not real apprise is installed: the `import apprise`
    # inside the route resolves through sys.modules first.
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
        assert outcome["resp"].get_json() == {
            "error": "HomeHoard could not send the test notification. "
                     "Check the notifier URL."}
    finally:
        release.set()
        caller.join(5)


def test_test_button_still_reports_success_and_failure(monkeypatch, auth_client):
    """The 204/400 answers are unchanged; only WHEN they come back is bounded."""
    class _FakeApprise:
        result = False

        def add(self, url):
            return True

        def notify(self, **kwargs):
            return self.result

    fake = _FakeApprise()
    monkeypatch.setitem(sys.modules, "apprise",
                        SimpleNamespace(Apprise=lambda: fake))

    fake.result = True
    assert auth_client.post("/api/v1/notifiers/test",
                            json={"url": SAFE_URL}).status_code == 204
    fake.result = False
    r = auth_client.post("/api/v1/notifiers/test", json={"url": SAFE_URL})
    assert r.status_code == 400
    assert r.get_json() == {
        "error": "HomeHoard could not send the test notification. "
                 "Check the notifier URL."}


def test_test_button_still_rejects_empty_and_unsafe_urls(auth_client):
    r = auth_client.post("/api/v1/notifiers/test", json={})
    assert r.status_code == 422 and r.get_json() == {"error": "Enter a notifier URL."}
    r = auth_client.post("/api/v1/notifiers/test", json={"url": ""})
    assert r.status_code == 422 and r.get_json() == {"error": "Enter a notifier URL."}
    r = auth_client.post("/api/v1/notifiers/test",
                        json={"url": "http://127.0.0.1/x"})
    assert r.status_code == 422
    assert r.get_json() == {"error": "This notifier URL is not allowed. "
                                     "Enter a different URL."}


# The ImportError fallback (no Apprise installed → 501 "no notification sender")
# is NOT retested here: test_notifier_dispatch.py's
# test_notifier_test_says_so_when_no_sender_is_installed owns that behavior.