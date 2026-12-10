"""The notifier digest is actionable: it names what to do AND links where to do it.

Rules pinned here:
* the restock section obeys never-hidden semantics like the rest of the digest —
  a notification outlives the session, so a hidden consumable stays out EVEN
  WHEN the sender is unlocked;
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes;
* the daily dispatch is change-aware (idea 215): an unchanged digest is skipped
  instead of re-notified, with one condensed "Still open" nudge per week — and
  dispatch state is written only when a delivery actually succeeded, so a
  failed send never silences the next retry.
"""
import copy
from datetime import timedelta

from app.extensions import db
from app.models import DispatchState, Group, Item, Notifier, User
from app.services.alerts import alert_digest
from app.timeutil import as_utc, utcnow
from app.api.notifiers import _attention_fingerprint


def _gid(app):
    with app.app_context():
        return db.session.query(Group).first().id


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def _owner_id(app):
    with app.app_context():
        return db.session.query(User).filter_by(email="t@t.com").first().id


def _seed_notifier(app):
    """One active notifier for the group, inserted directly: the save-time URL
    validation is bypassed on purpose — the recorder never touches the network,
    so the URL only needs to be plausible."""
    with app.app_context():
        n = Notifier(name="hook", url="https://example.com/hook",
                     is_active=True, group_id=_gid(app), user_id=_owner_id(app))
        db.session.add(n)
        db.session.commit()


def _record_sends(monkeypatch, ok=True):
    """Replace the notifier service with a recorder: appends (title, body) per
    call and reports every notifier as ok (or not). dispatch imports the symbol
    inside the function, so patching the module attribute is what it sees."""
    import app.services.notify as notify

    calls = []

    def fake_send(notifiers, *, title, body, sender=None):
        calls.append((title, body))
        return [{"id": n.id, "ok": ok,
                 "error": None if ok else "send failed"} for n in notifiers]

    monkeypatch.setattr(notify, "send_to_notifiers", fake_send)
    return calls


def _state(app, gid):
    with app.app_context():
        return db.session.get(DispatchState, gid)


def test_digest_includes_low_consumables_with_amounts(auth_client, app):
    it = _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    gid = _gid(app)

    with app.app_context():
        digest = alert_digest(gid)

    assert digest["isEmpty"] is False
    assert "AA batteries" in digest["text"]
    assert "11" in digest["text"], "no suggested amount — not actionable"
    assert digest["counts"]["restock"] == 1
    # The additive per-row key the dispatch fingerprint is built from.
    assert digest["lowStock"] == [{"id": it["id"], "name": "AA batteries",
                                   "suggestedQuantity": 11}]


def test_hidden_consumable_never_reaches_a_notification_even_unlocked(auth_client, app):
    it = _item(auth_client, "Secret Refill", quantity=0, minQuantity=2)
    with app.app_context():
        db.session.get(Item, it["id"]).hidden = True
        db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    with app.app_context():
        digest = alert_digest(_gid(app))

    assert "Secret Refill" not in digest["text"]
    assert digest["lowStock"] == []


def test_links_appear_only_when_public_url_is_set(auth_client, app):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    gid = _gid(app)

    with app.app_context():
        plain = alert_digest(gid)
        app.config["PUBLIC_URL"] = "https://ha.example/api/hassio_ingress/tok"
        linked = alert_digest(gid)
        app.config["PUBLIC_URL"] = ""

    assert "https://" not in plain["text"], "invented a link with no base URL"
    assert "https://ha.example/api/hassio_ingress/tok/#/restock" in linked["text"]


# ---- change-aware dispatch (idea 215) --------------------------------------

def test_unchanged_digest_is_skipped(auth_client, app, monkeypatch):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    _seed_notifier(app)
    calls = _record_sends(monkeypatch)

    r1 = auth_client.post("/api/v1/notifiers/dispatch")
    assert r1.get_json()["sent"] == 1
    assert len(calls) == 1

    r2 = auth_client.post("/api/v1/notifiers/dispatch")
    body = r2.get_json()
    assert body["sent"] == 0 and body["skipped"] == "unchanged"
    assert len(calls) == 1, "an unchanged digest re-notified the household"


def test_changed_digest_resends_in_full(auth_client, app, monkeypatch):
    it = _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    _seed_notifier(app)
    calls = _record_sends(monkeypatch)

    auth_client.post("/api/v1/notifiers/dispatch")
    assert len(calls) == 1

    # Stock drops further → the suggested amount changes → new fingerprint.
    with app.app_context():
        db.session.get(Item, it["id"]).quantity = 0
        db.session.commit()

    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.get_json()["sent"] == 1
    assert len(calls) == 2
    assert "buy 12" in calls[1][1], "changed digest did not resend the full body"


def test_weekly_nudge_fires_once_then_skips(auth_client, app, monkeypatch):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    _seed_notifier(app)
    calls = _record_sends(monkeypatch)

    auth_client.post("/api/v1/notifiers/dispatch")
    assert len(calls) == 1

    # Age the last full send past the nudge window (no time mock needed).
    gid = _gid(app)
    with app.app_context():
        db.session.get(DispatchState, gid).last_sent_at = (
            utcnow() - timedelta(days=8))
        db.session.commit()

    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.get_json()["sent"] == 1
    assert len(calls) == 2
    title, body = calls[1]
    assert title == "HomeHoard alerts"
    assert body.startswith("Still open (")
    assert body == ("Still open (1): 1 low, 0 overdue for return, "
                    "0 warranty expiring, 0 maintenance overdue")
    assert _state(app, gid).last_nudge_at is not None

    # The nudge already fired this week → no second one within 7 days.
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.get_json()["skipped"] == "unchanged"
    assert len(calls) == 2


def test_force_bypasses_the_skip_and_stays_owner_only(auth_client, app, monkeypatch):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    _seed_notifier(app)
    calls = _record_sends(monkeypatch)

    auth_client.post("/api/v1/notifiers/dispatch")
    assert auth_client.post("/api/v1/notifiers/dispatch").get_json()["skipped"] == "unchanged"

    gid = _gid(app)
    with app.app_context():
        db.session.get(DispatchState, gid).last_sent_at = (
            utcnow() - timedelta(days=8))
        db.session.commit()

    r = auth_client.post("/api/v1/notifiers/dispatch?force=1")
    body = r.get_json()
    assert body["sent"] == 1 and "skipped" not in body
    assert len(calls) == 2
    assert not calls[1][1].startswith("Still open ("), "force sent the nudge, not the digest"
    with app.app_context():
        assert calls[1][1] == alert_digest(gid)["text"]
        # The full-send upsert refreshed last_sent_at.
        assert (utcnow()
                - as_utc(db.session.get(DispatchState, gid).last_sent_at)
                < timedelta(minutes=1))

    # A non-owner member's force dispatch is still refused.
    with app.app_context():
        db.session.query(User).filter_by(email="t@t.com").first().is_owner = False
        db.session.commit()
    assert auth_client.post("/api/v1/notifiers/dispatch?force=1").status_code == 403
    assert len(calls) == 2


def test_attention_fingerprint_is_stable_order_free_and_sensitive():
    base = {
        "overdueCheckouts": [{"id": "c1", "name": "Ladder", "to": "Bob"}],
        "lowStock": [{"id": "r1", "name": "Batteries", "suggestedQuantity": 11},
                     {"id": "r2", "name": "Socks", "suggestedQuantity": 3}],
        "warrantyExpiringSoon": [{"id": "w1", "name": "Laptop",
                                  "expires": "2026-12-20"}],
        "maintenanceOverdue": [{"id": "m1", "name": "Oil change", "itemId": "i1",
                                "scheduled": "2026-12-01"}],
    }
    fp = _attention_fingerprint(base)
    assert fp == _attention_fingerprint(copy.deepcopy(base)), "unstable for identical content"

    reordered = copy.deepcopy(base)
    reordered["lowStock"].reverse()
    assert _attention_fingerprint(reordered) == fp, "row order must not matter"

    qty = copy.deepcopy(base)
    qty["lowStock"][0]["suggestedQuantity"] = 12
    assert _attention_fingerprint(qty) != fp, "suggested-quantity change ignored"

    renamed = copy.deepcopy(base)
    renamed["overdueCheckouts"][0]["name"] = "Stepladder"
    assert _attention_fingerprint(renamed) != fp, "rename ignored"

    added = copy.deepcopy(base)
    added["lowStock"].append({"id": "r3", "name": "Filters", "suggestedQuantity": 2})
    assert _attention_fingerprint(added) != fp, "added row ignored"

    removed = copy.deepcopy(base)
    removed["warrantyExpiringSoon"] = []
    assert _attention_fingerprint(removed) != fp, "removed row ignored"


def test_empty_digest_skips_first_and_writes_no_state(auth_client, app, monkeypatch):
    _item(auth_client, "Mug")  # kept, but nothing low / expired / due
    _seed_notifier(app)
    calls = _record_sends(monkeypatch)

    r = auth_client.post("/api/v1/notifiers/dispatch")
    body = r.get_json()
    assert body["sent"] == 0 and body["skipped"] == "no alerts"
    assert calls == []
    assert _state(app, _gid(app)) is None, "isEmpty touched the dispatch state"


def test_failed_delivery_writes_no_state_and_retries(auth_client, app, monkeypatch):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    _seed_notifier(app)
    calls = _record_sends(monkeypatch, ok=False)

    r = auth_client.post("/api/v1/notifiers/dispatch")
    body = r.get_json()
    assert body["sent"] == 0 and body["attempted"] == 1
    assert _state(app, _gid(app)) is None, "a failed send must not silence the next retry"

    r2 = auth_client.post("/api/v1/notifiers/dispatch")
    assert r2.get_json()["attempted"] == 1
    assert len(calls) == 2

    # Zero notifiers keeps today's behavior: attempted 0, no state either.
    gid = _gid(app)
    with app.app_context():
        db.session.query(Notifier).delete()
        db.session.commit()
    r3 = auth_client.post("/api/v1/notifiers/dispatch")
    assert r3.get_json()["attempted"] == 0
    assert _state(app, gid) is None