"""Notifiers used to be CRUD-only — nothing ever sent. POST /notifiers/dispatch
builds the current alert digest and sends it to the group's active notifiers
(meant to be driven by an HA automation, since the add-on has no scheduler).
Every URL is re-validated at send time (SSRF), and the digest logic is shared
with the HA summary sensor.
"""
import pytest
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.extensions import db
from app.models import Group, Item, MaintenanceEntry, Notifier
from app.services.alerts import alert_digest
from app.services.notify import send_to_notifiers, url_is_safe
from app.services.report_row import SCHEMA_VERSION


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
                                "maintenanceOverdue": 1,
                                "restock": 0}
    assert digest["isEmpty"] is False
    assert "Ladder" in digest["text"] and "Oil change" in digest["text"]
    # Rows now come from the report registry; the legacy per-entry keys are the
    # registry's re-mapped wire shape and must not drift.
    oc = digest["overdueCheckouts"]
    assert len(oc) == 1 and oc[0]["name"] == "Ladder" and oc[0]["to"] == "Bob"
    wp = digest["warrantyExpiringSoon"]
    assert len(wp) == 1 and wp[0]["name"] == "Laptop"
    mo = digest["maintenanceOverdue"]
    assert len(mo) == 1 and mo[0]["name"] == "Oil change" and mo[0]["itemId"] == drill.id


def test_alert_digest_is_empty_with_nothing_due(auth_client, app):
    with app.app_context():
        gid = db.session.query(Group).first().id
        db.session.add(Item(name="Mug", group_id=gid))  # no warranty/checkout
        db.session.commit()
        digest = alert_digest(gid)
    assert digest["isEmpty"] is True and digest["counts"]["overdueCheckouts"] == 0


def test_alert_digest_fails_loudly_on_unknown_item_ref(auth_client, app, monkeypatch):
    """The registry validator is the single gate: a digest row whose item_ref
    does not resolve must raise — never ship a stale row in the digest."""
    from app.services import report_registry

    now = datetime(2026, 8, 8, 12, 0, 0)
    with app.app_context():
        gid = db.session.query(Group).first().id
        db.session.add(Item(name="Ladder", group_id=gid, checked_out=True,
                            checked_out_to="Bob", checkout_due=now - timedelta(days=2)))
        db.session.commit()
        real_build = report_registry.build_checkout_overdue_row

        def _stale(item, *, action_url=""):
            row = real_build(item, action_url=action_url)
            row.item_ref = "item:00000000-0000-0000-0000-000000000000"
            return row

        monkeypatch.setattr(report_registry, "build_checkout_overdue_row", _stale)
        with pytest.raises(ValueError):
            alert_digest(gid, now=now)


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


def test_dispatch_rejects_a_malformed_digest_row(auth_client, app, monkeypatch):
    """The digest is rendered into a response / notification body, so its rows go
    through the versioned ReportRow contract first: a malformed alert row fails
    the dispatch with a clear 422 instead of rendering a broken alert."""

    import app.services.alerts as alerts_svc

    def _bad_digest(gid, now=None):
        return {
            "counts": {"restock": 0, "overdueCheckouts": 1, "warrantyExpiringSoon": 0,
                        "maintenanceOverdue": 0},
            "overdueCheckouts": [{"id": 1, "to": "Bob"}],
            "warrantyExpiringSoon": [],
            "maintenanceOverdue": [],
            "isEmpty": False,
            "text": "Overdue for return (1): Bob.",
        }

    monkeypatch.setattr(alerts_svc, "alert_digest", _bad_digest)
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 422
    assert "overdueCheckouts" in r.get_json()["error"]


def test_dispatch_rejects_a_stale_schema_version_digest_row(auth_client, app, monkeypatch):
    """The digest is rendered into a response / notification body, so its rows go
    through the versioned ReportRow contract first: a row emitted under a stale
    schema_version is refused with a clear 422 naming the bad row and reason, not
    rendered as a broken alert."""
    import app.api.notifiers as notifiers_api
    import app.services.alerts as alerts_svc

    monkeypatch.setattr(notifiers_api, "SCHEMA_VERSION", 2)

    def _good_digest(gid, now=None):
        return {
            "counts": {"restock": 0, "overdueCheckouts": 1, "warrantyExpiringSoon": 0,
                        "maintenanceOverdue": 0},
            "overdueCheckouts": [{"id": 1, "name": "Ladder", "to": "Bob"}],
            "warrantyExpiringSoon": [],
            "maintenanceOverdue": [],
            "isEmpty": False,
            "text": "Overdue for return (1): Bob.",
        }

    monkeypatch.setattr(alerts_svc, "alert_digest", _good_digest)
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 422
    assert "schema_version" in r.get_json()["error"]


def _saved_digest(gid, now=None, schema_version=SCHEMA_VERSION):
    """A saved digest payload: the schema_version it was saved under rides
    alongside the digest body (counts / rows / text), the shape alert_digest emits."""
    return {
        "schema_version": schema_version,
        "counts": {"restock": 0, "overdueCheckouts": 0, "warrantyExpiringSoon": 0,
                   "maintenanceOverdue": 0},
        "overdueCheckouts": [],
        "warrantyExpiringSoon": [],
        "maintenanceOverdue": [],
        "isEmpty": True,
        "text": "No HomeHoard alerts.",
    }


def test_dispatch_accepts_a_saved_digest_with_the_current_version(auth_client, app, monkeypatch):
    """A saved digest that records the current schema_version loads and dispatches."""
    import app.services.alerts as alerts_svc
    monkeypatch.setattr(alerts_svc, "alert_digest", _saved_digest)
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200 and r.get_json()["skipped"] == "no alerts"


def test_dispatch_rejects_a_saved_digest_with_a_stale_schema_version(auth_client, app, monkeypatch):
    """A saved digest from a stale schema_version is refused loudly (422), not
    rendered into a notification body as if it were current."""
    import app.services.alerts as alerts_svc
    monkeypatch.setattr(alerts_svc, "alert_digest",
                        lambda gid, now=None: _saved_digest(gid, now, schema_version=2))
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 422
    assert "schema_version" in r.get_json()["error"]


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
        assert _apprise_send(secret_url, "t", "b") is False

    records = [r for r in caplog.records if r.name == "homehoard.notify"]
    assert len(records) == 1
    msg = records[0].getMessage()
    assert "ConnectionError" in msg and "tgram" in msg
    assert "SECRET-BOT-TOKEN" not in msg and "123456" not in msg
