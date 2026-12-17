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


def test_alert_digest_pins_the_rule_boundaries(auth_client, app):
    """The date semantics, at the edges: the warranty window is inclusive —
    expiring today or +30 days in counts, +31 does not; a checkout due today
    and a maintenance entry scheduled today are due today, NOT overdue."""
    now = datetime(2026, 8, 8, 12, 0, 0)
    midnight = datetime(2026, 8, 8)  # the local "today", stored UI-style
    with app.app_context():
        gid = db.session.query(Group).first().id
        db.session.add_all([
            Item(name="Warranty today", group_id=gid, warranty_expires=midnight),
            Item(name="Warranty +30", group_id=gid,
                 warranty_expires=midnight + timedelta(days=30)),
            Item(name="Warranty +31", group_id=gid,
                 warranty_expires=midnight + timedelta(days=31)),
        ])
        drill = Item(name="Drill", group_id=gid, checked_out=True,
                     checkout_due=midnight)
        db.session.add(drill)
        db.session.flush()
        db.session.add(MaintenanceEntry(name="Filter change", item_id=drill.id,
                                        scheduled_date=midnight))
        db.session.commit()
        digest = alert_digest(gid, now=now)

    assert [w["name"] for w in digest["warrantyExpiringSoon"]] == [
        "Warranty today", "Warranty +30"]
    assert digest["counts"]["warrantyExpiringSoon"] == 2
    # due today is not overdue — on either rule
    assert digest["counts"]["overdueCheckouts"] == 0
    assert digest["counts"]["maintenanceOverdue"] == 0
    # ...but a checkout due today IS the due-soon nudge's first day
    assert digest["counts"]["checkoutDueSoon"] == 1


def test_attention_rule_table_declares_every_rule_once():
    """The five attention rules are data, declared once: every surface reads
    windows, caps and visibility from this table instead of re-declaring them.
    never-hidden is the security invariant — notification text outlives the
    sender's session."""
    from app.services.alerts import (ATTENTION_RULES, CHECKOUT_DUE_SOON_DAYS,
                                     WARRANTY_SOON_DAYS)

    rules = {r.key: r for r in ATTENTION_RULES}
    assert set(rules) == {"overdueCheckouts", "checkoutDueSoon", "restock",
                          "warrantyExpiringSoon", "maintenanceOverdue"}
    assert all(r.visibility == "never_hidden" for r in rules.values())
    # the one window declaration, referenced — not repeated
    assert rules["warrantyExpiringSoon"].window_days == WARRANTY_SOON_DAYS
    assert rules["checkoutDueSoon"].window_days == CHECKOUT_DUE_SOON_DAYS
    assert all(r.cap == 10 for r in rules.values())
    # the due-soon section is the one that caps itself to the text line's
    # 10 names; the actionable sections carry every flagged row
    assert rules["checkoutDueSoon"].section_cap == 10
    assert all(r.section_cap is None for k, r in rules.items()
               if k != "checkoutDueSoon")
    # the longer windows /ha/summary extends with, declared on the same rule
    assert rules["warrantyExpiringSoon"].extended_window_days == 90
    assert rules["maintenanceOverdue"].extended_window_days == 30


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
