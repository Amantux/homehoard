"""The notifier digest is actionable: it names what to do AND links where to do it.

Three rules pinned here:
* the restock section obeys never-hidden semantics like the rest of the digest —
  a notification outlives the session, so a hidden consumable stays out EVEN
  WHEN the sender is unlocked;
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes;
* checked-out items due back within CHECKOUT_DUE_SOON_DAYS are their own
  section — disjoint from overdue, sorted by due, capped at 10 names.
"""
from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models import AttentionAck, Group, Item, MaintenanceEntry
from app.services.alerts import CHECKOUT_DUE_SOON_DAYS, alert_digest, hidden_ack_pairs
from app.timeutil import to_local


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


def test_digest_includes_low_consumables_with_amounts(auth_client, app):
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    gid = _gid(app)

    with app.app_context():
        digest = alert_digest(gid)

    assert digest["isEmpty"] is False
    assert "AA batteries" in digest["text"]
    assert "11" in digest["text"], "no suggested amount — not actionable"
    assert digest["counts"]["restock"] == 1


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


def test_acked_due_soon_checkout_steps_aside_like_an_overdue_one(auth_client, app, gid):
    """A due-soon lend carries the same 'checkout' ack family as an overdue one, so
    acknowledging it silences the due-soon section too — and the row is counted as
    set aside."""
    today = _local_today(app)
    lend = _lend(auth_client, "Drill", today + timedelta(days=1), person="Alex")

    with app.app_context():
        digest = alert_digest(gid, now=NOW)
        assert digest["counts"]["checkoutDueSoon"] == 1
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=lend["id"]))
        db.session.commit()
        digest = alert_digest(gid, now=NOW)

    assert digest["checkoutDueSoon"] == []
    assert digest["counts"]["checkoutDueSoon"] == 0
    assert "Drill" not in digest["text"]
    assert digest["hiddenAttention"]["checkout"] == 1


def test_digest_hides_acked_rows_and_counts_them_hidden(auth_client, app, gid):
    """An acked / snoozed alert is not part of the report — and the hidden counts say
    how many rows the household set aside."""
    with app.app_context():
        drill = Item(name="Drill", group_id=gid, checked_out=True, checked_out_to="Bob",
                     checkout_due=datetime.utcnow() - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=drill.id,
                                    reason="borrowed for the deck"))
        batteries = Item(name="AA batteries", group_id=gid, quantity=1, min_quantity=4,
                         warranty_expires=datetime.utcnow() + timedelta(days=10))
        db.session.add(batteries)
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="restock", item_id=batteries.id))
        db.session.add(AttentionAck(group_id=gid, kind="warranty", item_id=batteries.id))
        db.session.commit()
        digest = alert_digest(gid)

    assert digest["counts"] == {"restock": 0, "overdueCheckouts": 0, "checkoutDueSoon": 0,
                                "warrantyExpiringSoon": 0, "maintenanceOverdue": 0}
    assert digest["overdueCheckouts"] == [] and digest["warrantyExpiringSoon"] == []
    assert digest["checkoutDueSoon"] == []
    assert digest["maintenanceOverdue"] == []
    assert "Drill" not in digest["text"] and "AA batteries" not in digest["text"]
    assert digest["isEmpty"] is True
    assert digest["hiddenAttention"] == {"checkout": 1, "restock": 1, "warranty": 1, "maintenance": 0}


def test_snoozed_maintenance_reappears_once_the_snooze_runs_out(app, gid):
    """A snooze hides its row until until_date passes; after that the row is back."""
    now = datetime(2026, 12, 1, 12, 0, 0)
    with app.app_context():
        furnace = Item(name="Furnace", group_id=gid)
        db.session.add(furnace)
        db.session.flush()
        furnace_id = furnace.id
        db.session.add(MaintenanceEntry(name="Filter change", item_id=furnace_id,
                                       scheduled_date=now - timedelta(days=5)))
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="maintenance", item_id=furnace_id,
                                   until_date=now.date() + timedelta(days=2)))
        db.session.commit()

        assert hidden_ack_pairs(gid, today=to_local(now).date()) == {("maintenance", furnace_id)}
        d = alert_digest(gid, now=now)
    assert d["counts"]["maintenanceOverdue"] == 0
    assert d["maintenanceOverdue"] == []
    assert d["hiddenAttention"]["maintenance"] == 1

    with app.app_context():
        db.session.query(AttentionAck).filter_by(group_id=gid, kind="maintenance",
                                                 item_id=furnace_id).one().until_date = now.date()
        db.session.commit()
        d = alert_digest(gid, now=now)
    assert d["counts"]["maintenanceOverdue"] == 1
    assert d["maintenanceOverdue"][0]["name"] == "Filter change"


def test_acked_checkout_disappears_from_digest_and_ha_summary_together(auth_client, app, gid):
    """The dashboard (built on /ha/summary) and the notification digest are two read
    paths of one alert policy — an acked checkout must step aside from BOTH, and the
    two must still answer the same question about how many rows were set aside."""
    with app.app_context():
        drill = Item(name="Drill", group_id=gid, checked_out=True, checked_out_to="Bob",
                     checkout_due=datetime.utcnow() - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=drill.id,
                                    reason="borrowed for the deck"))
        db.session.commit()
        digest = alert_digest(gid)

    summary = auth_client.get("/api/v1/ha/summary").get_json()

    # The acked (hidden) lend is gone from the digest's overdue lends — no nag, and
    # nothing actionable left on a phone notification.
    assert digest["overdueCheckouts"] == []
    assert digest["counts"]["overdueCheckouts"] == 0
    assert digest["isEmpty"] is True
    # ... and from the summary the dashboard's attention strip is built from, so the
    # acked checkout is not offered back as an attention row to acknowledge again.
    assert summary["checkedOutItems"] == []
    assert summary["totals"]["checkedOut"] == 0
    # The two read paths agreed on the row being hidden all along.
    assert digest["hiddenAttention"] == summary["hiddenAttention"]


def test_vault_hidden_checkout_never_reaches_the_digest_even_when_unlocked(auth_client, app, gid):
    """A lend that is vault-hidden is a hidden row for the digest exactly as it is for
    the HA summary: the notification must not name it, whatever the sender's lock state.
    (A sender who IS unlocked must still not — the digest outlives the session.)"""
    with app.app_context():
        drill = Item(name="Secret Drill", group_id=gid, checked_out=True, checked_out_to="Bob",
                     checkout_due=datetime.utcnow() - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        db.session.get(Item, drill.id).hidden = True
        db.session.commit()
        auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
        auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
        digest = alert_digest(gid)
        summary = auth_client.get("/api/v1/ha/summary").get_json()

    assert digest["overdueCheckouts"] == []
    assert digest["counts"]["overdueCheckouts"] == 0
    assert summary["checkedOutItems"] == []
    assert summary["totals"]["checkedOut"] == 0
    assert digest["hiddenAttention"] == summary["hiddenAttention"]

