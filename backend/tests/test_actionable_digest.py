"""The notifier digest is actionable: it names what to do AND links where to do it.

Two rules pinned here:
* the restock section obeys never-hidden semantics like the rest of the digest —
  a notification outlives the session, so a hidden consumable stays out EVEN
  WHEN the sender is unlocked;
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes.
"""
from datetime import date, datetime, timedelta

from app.extensions import db
from app.models import AttentionAck, Group, Item, MaintenanceEntry
from app.services.alerts import alert_digest, hidden_ack_pairs
from app.timeutil import to_local, utcnow


def _gid(app):
    with app.app_context():
        return db.session.query(Group).first().id


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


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

    assert digest["counts"] == {"restock": 0, "overdueCheckouts": 0,
                                "warrantyExpiringSoon": 0, "maintenanceOverdue": 0}
    assert digest["overdueCheckouts"] == [] and digest["warrantyExpiringSoon"] == []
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


def test_digest_recent_actions_are_the_last_ten_newest_first(auth_client, app, gid):
    """The dashboard's "Recently handled" feed: the last ~10 ack/snooze actions, newest
    first, each with the action, the target, the timestamp and the snooze resurface date."""
    base = datetime(2026, 11, 20, 8, 0, 0)
    with app.app_context():
        items = []
        for n in range(12):
            it = Item(name=f"Drill {n}", group_id=gid, checked_out=True, checked_out_to="Bob",
                      checkout_due=datetime.utcnow() - timedelta(days=2))
            db.session.add(it)
            db.session.flush()
            db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=it.id,
                                        reason="borrowed", acked_at=base + timedelta(hours=n)))
            items.append(it)
        db.session.commit()
        actions = alert_digest(gid)["recentActions"]

    assert len(actions) == 10
    assert [a["name"] for a in actions] == [f"Drill {n}" for n in range(11, 1, -1)]


def test_digest_recent_actions_carry_action_timestamp_and_snooze_resurface(auth_client, app, gid):
    with app.app_context():
        drill = Item(name="Drill", group_id=gid, checked_out=True, checked_out_to="Bob",
                     checkout_due=datetime.utcnow() - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=drill.id,
                                    reason="borrowed for the deck",
                                    acked_at=datetime(2026, 11, 27, 9, 0, 0),
                                    until_date=date(2026, 12, 15)))
        db.session.commit()
        drill_id = drill.id
        action = alert_digest(gid)["recentActions"][0]

    assert action["action"] == "snooze"
    assert action["kind"] == "checkout"
    assert action["itemId"] == drill_id
    assert action["name"] == "Drill"
    assert action["timestamp"] == "2026-11-27T09:00:00+00:00"
    assert action["untilDate"] == "2026-12-15"


def test_digest_recent_actions_drop_an_undone_action(auth_client, app, gid):
    """An action the household undid (its ack cleared) is not in the recent log — the log
    is derived from the ack rows, so the undo removes the entry."""
    with app.app_context():
        drill = Item(name="Drill", group_id=gid, checked_out=True, checked_out_to="Bob",
                     checkout_due=datetime.utcnow() - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=drill.id,
                                    reason="borrowed for the deck",
                                    acked_at=datetime(2026, 11, 27, 9, 0, 0)))
        db.session.commit()
        assert len(alert_digest(gid)["recentActions"]) == 1
        db.session.delete(
            db.session.query(AttentionAck).filter_by(group_id=gid, kind="checkout",
                                                     item_id=drill.id).one())
        db.session.commit()
        assert alert_digest(gid)["recentActions"] == []


def test_digest_exposes_snoozed_until_for_an_active_snooze(app, gid):
    """A row on an active snooze: the row lists still hide it (the hiding rule is
    untouched), and the payload carries the row in `snoozedAttention` with the date
    it comes back — so a surface can badge it and say when it is due again."""
    now = datetime(2026, 12, 1, 12, 0, 0)
    with app.app_context():
        drill = Item(name="Drill", group_id=gid, checked_out=True, checked_out_to="Bob",
                     checkout_due=now - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        drill_id = drill.id
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=drill.id,
                                    reason="borrowed for the deck",
                                    until_date=(now + timedelta(days=3)).date()))
        db.session.commit()
        digest = alert_digest(gid, now=now)

    assert digest["overdueCheckouts"] == [], "the hiding rule must not change"
    assert digest["snoozedAttention"] == [
        {"kind": "checkout", "itemId": drill_id, "name": "Drill",
         "snoozedUntil": "2026-12-04"}]


def test_digest_rows_without_a_snooze_carry_no_snoozed_until(app, gid):
    """No snooze record → no `snoozedUntil` key on the row (absent, not null), and
    the row is not in `snoozedAttention`. A pure ack is not a snooze: it hides its
    row but carries no resurface date, so it invents none."""
    now = datetime(2026, 12, 1, 12, 0, 0)
    with app.app_context():
        plain = Item(name="Plain Drill", group_id=gid, checked_out=True,
                     checked_out_to="Bob", checkout_due=now - timedelta(days=2))
        acked = Item(name="Acked Drill", group_id=gid, checked_out=True,
                     checked_out_to="Bob", checkout_due=now - timedelta(days=2))
        db.session.add_all([plain, acked])
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=acked.id,
                                    reason="handled"))
        db.session.commit()
        digest = alert_digest(gid, now=now)

    rows = digest["overdueCheckouts"]
    assert [r["name"] for r in rows] == ["Plain Drill"]
    assert "snoozedUntil" not in rows[0]
    assert digest["snoozedAttention"] == []


def test_digest_reports_a_past_snoozed_until_on_the_resurfaced_row(app, gid):
    """Once the snooze date passes the row reappears on its own — and still carries
    its (now past) `snoozedUntil`, so the frontend can tell a resurfaced snooze
    from a brand-new alert instead of guessing."""
    now = datetime(2026, 12, 1, 12, 0, 0)
    with app.app_context():
        drill = Item(name="Drill", group_id=gid, checked_out=True, checked_out_to="Bob",
                     checkout_due=now - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=drill.id,
                                    reason="borrowed for the deck",
                                    until_date=(now - timedelta(days=1)).date()))
        db.session.commit()
        digest = alert_digest(gid, now=now)

    rows = digest["overdueCheckouts"]
    assert len(rows) == 1
    assert rows[0]["name"] == "Drill"
    assert rows[0]["snoozedUntil"] == "2026-11-30"
    assert digest["snoozedAttention"] == [], "the snooze is no longer active"


def test_ha_summary_carries_the_same_snoozed_until(auth_client, app, gid):
    """The dashboard's source of truth (/ha/summary) answers the same question the
    digest does: active snoozes in `snoozedAttention`, a resurfaced row with its
    past `snoozedUntil`, a plain row without the key."""
    today = to_local(utcnow()).date()
    with app.app_context():
        snoozed = Item(name="Snoozed Drill", group_id=gid, checked_out=True,
                       checked_out_to="Bob",
                       checkout_due=datetime.utcnow() - timedelta(days=2))
        resurfaced = Item(name="Resurfaced Drill", group_id=gid, checked_out=True,
                          checked_out_to="Bob",
                          checkout_due=datetime.utcnow() - timedelta(days=2))
        plain = Item(name="Plain Drill", group_id=gid, checked_out=True,
                     checked_out_to="Bob",
                     checkout_due=datetime.utcnow() - timedelta(days=2))
        db.session.add_all([snoozed, resurfaced, plain])
        db.session.flush()
        db.session.add(AttentionAck(group_id=gid, kind="checkout", item_id=snoozed.id,
                                    reason="later", until_date=today + timedelta(days=3)))
        db.session.add(AttentionAck(group_id=gid, kind="checkout",
                                    item_id=resurfaced.id, reason="later",
                                    until_date=today - timedelta(days=1)))
        db.session.commit()
        snoozed_id = snoozed.id

    summary = auth_client.get("/api/v1/ha/summary").get_json()
    assert summary["snoozedAttention"] == [
        {"kind": "checkout", "itemId": snoozed_id, "name": "Snoozed Drill",
         "snoozedUntil": (today + timedelta(days=3)).isoformat()}]
    rows = {r["name"]: r for r in summary["checkedOutItems"]}
    assert "Snoozed Drill" not in rows, "an active snooze still hides the row"
    assert rows["Resurfaced Drill"]["snoozedUntil"] == (today - timedelta(days=1)).isoformat()
    assert "snoozedUntil" not in rows["Plain Drill"]


def test_snoozed_attention_never_names_a_vault_hidden_item_even_unlocked(auth_client, app, gid):
    """The payload outlives the session like everything the digest names: a snoozed
    row whose item is vault-hidden is skipped, indistinguishable from one never
    snoozed — even when the reading session is unlocked."""
    with app.app_context():
        drill = Item(name="Secret Drill", group_id=gid, checked_out=True,
                     checked_out_to="Bob",
                     checkout_due=datetime.utcnow() - timedelta(days=2))
        db.session.add(drill)
        db.session.flush()
        db.session.add(AttentionAck(
            group_id=gid, kind="checkout", item_id=drill.id,
            until_date=to_local(utcnow()).date() + timedelta(days=3)))
        db.session.get(Item, drill.id).hidden = True
        db.session.commit()
        auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
        auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
        digest = alert_digest(gid)

    assert digest["snoozedAttention"] == []
