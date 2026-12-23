"""The notifier digest is actionable: it names what to do AND links where to do it.

Four rules pinned here:
* the restock section obeys never-hidden semantics like the rest of the digest —
  a notification outlives the session, so a hidden consumable stays out EVEN
  WHEN the sender is unlocked;
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes;
* checked-out items due back within CHECKOUT_DUE_SOON_DAYS are their own
  section — disjoint from overdue, sorted by due, capped at 10 names.
* the daily dispatch is change-aware (idea 215): an unchanged digest is skipped
  instead of re-notified, with one condensed "Still open" nudge per week — and
  dispatch state is written only when a delivery actually succeeded, so a
  failed send never silences the next retry.
"""
import copy
from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models import DispatchState, Group, Item, Notifier, User
from app.services.alerts import CHECKOUT_DUE_SOON_DAYS, alert_digest
from app.timeutil import as_utc, to_local, utcnow
from app.api.notifiers import _attention_fingerprint


def _gid(app):
    with app.app_context():
        return db.session.query(Group).first().id


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


# A fixed instant, so the digest never reads a moving clock. Dues are derived
# from the household-LOCAL date of this instant (the same date alert_digest
# compares against), never hardcoded calendar days — no midnight flakes.
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)


def _local_today(app):
    with app.app_context():
        return to_local(NOW).date()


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


def test_hidden_overdue_checkout_never_reaches_a_notification(auth_client, app):
    # P109/SF2: the overdue-checkout section went unfiltered, so a hidden lent
    # item's NAME rode along in the push body. A visible control proves the
    # section itself still fires.
    from datetime import timedelta

    from app.timeutil import utcnow

    shown = _item(auth_client, "Lent Ladder")
    hidden = _item(auth_client, "Secret Lent Camera")
    with app.app_context():
        for it, is_hidden in ((shown, False), (hidden, True)):
            row = db.session.get(Item, it["id"])
            row.checked_out = True
            row.checked_out_to = "Sam"
            row.checkout_due = utcnow() - timedelta(days=3)
            row.hidden = is_hidden
        db.session.commit()

    with app.app_context():
        digest = alert_digest(_gid(app))

    names = [c["name"] for c in digest["overdueCheckouts"]]
    assert names == ["Lent Ladder"]
    assert "Secret Lent Camera" not in digest["text"]


# ---- due-soon checkouts -----------------------------------------------------

def _lend(auth_client, name, due, person="Alex"):
    item = _item(auth_client, name)
    auth_client.post(
        f"/api/v1/items/{item['id']}/checkout",
        json={"person": person, "due": due.isoformat() if due else None},
    )
    return item


def test_checkout_due_soon_is_its_own_digest_section(auth_client, app):
    """Due in 2 days: warned about, NOT overdue, and empty is False on its own."""
    today = _local_today(app)
    _lend(auth_client, "Hammer", today + timedelta(days=2), person="Alex")

    with app.app_context():
        app.config["PUBLIC_URL"] = "https://hh.example"
        digest = alert_digest(_gid(app), now=NOW)
        app.config["PUBLIC_URL"] = ""

    assert digest["counts"]["checkoutDueSoon"] == 1
    assert digest["counts"]["overdueCheckouts"] == 0
    assert digest["overdueCheckouts"] == []
    assert digest["isEmpty"] is False, "due-soon alone must not read as 'nothing to report'"
    assert "Due back within 3 days (1): Hammer (to Alex)." in digest["text"]
    assert "https://hh.example/#/checkouts" in digest["text"]


def test_checkout_due_soon_window_is_inclusive_at_both_ends(auth_client, app):
    """Due today and due exactly N days out are inside the window."""
    today = _local_today(app)
    _lend(auth_client, "Due Today", today)
    _lend(auth_client, "Due Edge", today + timedelta(days=CHECKOUT_DUE_SOON_DAYS))

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert digest["counts"]["checkoutDueSoon"] == 2
    assert digest["counts"]["overdueCheckouts"] == 0


def test_checkout_beyond_the_window_is_not_alerted(auth_client, app):
    today = _local_today(app)
    _lend(auth_client, "Far Lend", today + timedelta(days=10))

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert digest["counts"]["checkoutDueSoon"] == 0
    assert digest["counts"]["overdueCheckouts"] == 0
    assert "Far Lend" not in digest["text"]
    assert digest["isEmpty"] is True


def test_checkout_due_yesterday_is_overdue_only(auth_client, app):
    """The two sections are disjoint: an overdue item is never also due-soon."""
    today = _local_today(app)
    _lend(auth_client, "Late Lend", today - timedelta(days=1))

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert digest["counts"]["overdueCheckouts"] == 1
    assert digest["counts"]["checkoutDueSoon"] == 0
    assert "Overdue for return (1): Late Lend (to Alex)." in digest["text"]
    assert "Due back within" not in digest["text"]


def test_checkout_due_soon_array_is_sorted_by_due(auth_client, app):
    today = _local_today(app)
    later = _lend(auth_client, "Later Lend", today + timedelta(days=3), person="Cara")
    sooner = _lend(auth_client, "Sooner Lend", today + timedelta(days=1), person="Bo")

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    entries = digest["checkoutDueSoon"]
    assert [e["name"] for e in entries] == ["Sooner Lend", "Later Lend"]
    assert entries[0] == {"id": sooner["id"], "name": "Sooner Lend",
                          "to": "Bo", "due": (today + timedelta(days=1)).isoformat()}
    assert entries[1] == {"id": later["id"], "name": "Later Lend",
                          "to": "Cara", "due": (today + timedelta(days=3)).isoformat()}


def test_checkout_due_soon_names_and_array_cap_at_ten(auth_client, app):
    """11 due-soon items: counts is the true total, the line and the array cap
    at 10. Distinct times on one date make the due-sort deterministic."""
    today = _local_today(app)
    for h in range(11):
        _lend(auth_client, f"Tool {h:02d}",
              datetime(today.year, today.month, today.day, h), person="Bo")

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert digest["counts"]["checkoutDueSoon"] == 11
    assert [e["name"] for e in digest["checkoutDueSoon"]] == [f"Tool {h:02d}" for h in range(10)]
    assert "Due back within 3 days (11):" in digest["text"]
    line = next(ln for ln in digest["text"].splitlines()
                if ln.startswith("Due back within"))
    for h in range(10):
        assert f"Tool {h:02d}" in line
    assert "Tool 10" not in line, "the 11th name belongs to the count, not the line"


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
                    "0 due soon, 0 warranty expiring, "
                    "0 maintenance overdue")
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

    due = copy.deepcopy(base)
    due["checkoutDueSoon"] = [{"id": "d1", "name": "Hammer", "to": "Alex",
                               "due": "2026-06-17"}]
    assert _attention_fingerprint(due) != fp, "due-soon row ignored"

    # The due-soon array is capped at 10 rows while its count is not: a
    # count-only change (an 11th item entering the window) must retrigger.
    counted = copy.deepcopy(base)
    counted["counts"] = {"checkoutDueSoon": 11}
    assert _attention_fingerprint(counted) != fp, "count-only change ignored"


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
