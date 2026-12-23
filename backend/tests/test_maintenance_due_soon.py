"""The digest also tells you about maintenance coming due within 30 days.

Pinned here:
* the due-soon window is inclusive at both ends (today … today+30) and is the
  SAME window /ha/summary counts as maintenance.upcoming30, so the two surfaces
  never drift apart;
* it is disjoint from the overdue section (< today vs >= today) by construction,
  so an entry lands in exactly one of them or neither;
* hidden items' maintenance stays out EVEN WHEN the sender's session is vault
  unlocked — a notification outlives the session (never_hidden, like the rest
  of the digest);
* maintenance merely due soon still makes isEmpty False, so dispatch does not
  skip the send when that is the only news;
* the tap-through link appears only when PUBLIC_URL is configured.
"""
from datetime import datetime, timedelta

from app.extensions import db
from app.models import Item, MaintenanceEntry
from app.services.alerts import MAINTENANCE_DUE_SOON_DAYS, alert_digest

# A frozen instant, naive = UTC (how rows are stored); the test config's
# display zone is UTC too, so "today" is unambiguous.
NOW = datetime(2026, 6, 15, 12, 0, 0)
TODAY = NOW.date()


def _day(offset_days):
    """A scheduled date `offset_days` from today, at UTC midnight the way the
    UI's date input saves calendar dates."""
    return datetime.combine(TODAY + timedelta(days=offset_days), datetime.min.time())


def _seed(app, gid):
    """Four open entries straddling the window — inserted newest-first so the
    sorted output proves the sort, not the insertion order:
    yesterday (overdue), today and today+30 (due soon, both bounds inclusive),
    today+31 (outside the window)."""
    with app.app_context():
        furnace = Item(name="Furnace", group_id=gid)
        drill = Item(name="Drill", group_id=gid)
        db.session.add_all([furnace, drill])
        db.session.flush()
        db.session.add_all([
            MaintenanceEntry(name="Belt swap", item_id=drill.id,
                             scheduled_date=_day(31)),
            MaintenanceEntry(name="Deep clean", item_id=furnace.id,
                             scheduled_date=_day(30)),
            MaintenanceEntry(name="Filter change", item_id=furnace.id,
                             scheduled_date=_day(0)),
            MaintenanceEntry(name="Oil change", item_id=drill.id,
                             scheduled_date=_day(-1)),
        ])
        db.session.commit()


def test_due_soon_window_is_inclusive_and_disjoint_from_overdue(auth_client, app, gid):
    _seed(app, gid)
    with app.app_context():
        digest = alert_digest(gid, now=NOW)

    soon = digest["maintenanceDueSoon"]
    # Both bounds inclusive, sorted by scheduled date — not insertion order.
    assert [e["name"] for e in soon] == ["Filter change", "Deep clean"]
    assert [e["scheduled"] for e in soon] == [TODAY.isoformat(), _day(30).date().isoformat()]
    assert {e["itemName"] for e in soon} == {"Furnace"}
    assert set(soon[0]) == {"id", "name", "itemId", "itemName", "scheduled"}
    assert digest["counts"]["maintenanceDueSoon"] == 2

    # The overdue section keeps exactly the yesterday entry; the >30-days entry
    # is in neither section, and the two sets cannot overlap.
    assert [e["name"] for e in digest["maintenanceOverdue"]] == ["Oil change"]
    assert {e["id"] for e in digest["maintenanceOverdue"]}.isdisjoint(
        {e["id"] for e in soon})
    assert digest["counts"]["maintenanceOverdue"] == 1

    assert "Maintenance due within 30 days (2):" in digest["text"]
    assert "Filter change [Furnace]" in digest["text"]
    assert "Deep clean [Furnace]" in digest["text"]
    assert "Belt swap" not in digest["text"], "outside the window leaked into the digest"


def test_window_agrees_with_the_ha_summary_upcoming30_count(auth_client, app, gid, monkeypatch):
    """The digest's due-soon window IS /ha/summary's maintenance.upcoming30:
    the +30 entry counts on both surfaces, the +31 entry on neither."""
    _seed(app, gid)
    import app.api.ha as ha
    monkeypatch.setattr(ha, "utcnow", lambda: NOW)
    summary = auth_client.get("/api/v1/ha/summary").get_json()
    with app.app_context():
        digest = alert_digest(gid, now=NOW)
    assert summary["maintenance"]["upcoming30"] == 2
    assert digest["counts"]["maintenanceDueSoon"] == summary["maintenance"]["upcoming30"]
    assert MAINTENANCE_DUE_SOON_DAYS == 30


def test_hidden_items_maintenance_never_reaches_the_digest_even_unlocked(auth_client, app, gid):
    with app.app_context():
        secret = Item(name="Secret Furnace", group_id=gid, hidden=True)
        db.session.add(secret)
        db.session.flush()
        db.session.add(MaintenanceEntry(name="Secret Filter change",
                                        item_id=secret.id, scheduled_date=_day(0)))
        db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    # The test only means something if the session really is unlocked: a
    # default-visibility read would now show the hidden item.
    assert auth_client.get("/api/v1/vault/status").get_json()["locked"] is False

    with app.app_context():
        digest = alert_digest(gid, now=NOW)

    assert digest["maintenanceDueSoon"] == []
    assert digest["counts"]["maintenanceDueSoon"] == 0
    assert "Secret Furnace" not in digest["text"]
    assert "Secret Filter change" not in digest["text"]


def test_digest_is_not_silent_when_only_maintenance_is_due_soon(auth_client, app, gid):
    with app.app_context():
        kettle = Item(name="Kettle", group_id=gid)
        db.session.add(kettle)
        db.session.flush()
        db.session.add(MaintenanceEntry(name="Descale", item_id=kettle.id,
                                        scheduled_date=_day(10)))
        db.session.commit()
        digest = alert_digest(gid, now=NOW)
    assert digest["isEmpty"] is False
    assert digest["counts"] == {"restock": 0, "overdueCheckouts": 0,
                                "checkoutDueSoon": 0,
                                "warrantyExpiringSoon": 0, "maintenanceOverdue": 0,
                                "maintenanceDueSoon": 1}
    assert "Descale [Kettle]" in digest["text"]


def test_existing_sections_keep_their_shape_with_the_new_one(auth_client, app, gid):
    with app.app_context():
        ladder = Item(name="Ladder", group_id=gid, checked_out=True,
                      checked_out_to="Bob", checkout_due=NOW - timedelta(days=2))
        batteries = Item(name="AA batteries", group_id=gid, quantity=1,
                         min_quantity=4, target_quantity=12)
        drill = Item(name="Drill", group_id=gid,
                     warranty_expires=NOW + timedelta(days=10))
        db.session.add_all([ladder, batteries, drill])
        db.session.flush()
        overdue_entry = MaintenanceEntry(name="Oil change", item_id=drill.id,
                                         scheduled_date=_day(-1))
        soon_entry = MaintenanceEntry(name="Filter change", item_id=ladder.id,
                                      scheduled_date=_day(0))
        db.session.add_all([overdue_entry, soon_entry])
        db.session.commit()
        digest = alert_digest(gid, now=NOW)
        ids = {"ladder": ladder.id, "drill": drill.id,
               "overdue": overdue_entry.id, "soon": soon_entry.id}

    assert digest["counts"] == {"restock": 1, "overdueCheckouts": 1,
                                "checkoutDueSoon": 0,
                                "warrantyExpiringSoon": 1, "maintenanceOverdue": 1,
                                "maintenanceDueSoon": 1}
    assert digest["overdueCheckouts"] == [
        {"id": ids["ladder"], "name": "Ladder", "to": "Bob"}]
    assert digest["warrantyExpiringSoon"] == [
        {"id": ids["drill"], "name": "Drill",
         "expires": (NOW + timedelta(days=10)).date().isoformat()}]
    assert digest["maintenanceOverdue"] == [
        {"id": ids["overdue"], "name": "Oil change", "itemId": ids["drill"],
         "scheduled": _day(-1).date().isoformat()}]
    assert digest["maintenanceDueSoon"] == [
        {"id": ids["soon"], "name": "Filter change", "itemId": ids["ladder"],
         "itemName": "Ladder", "scheduled": TODAY.isoformat()}]

    text = digest["text"]
    assert "Overdue for return (1): Ladder (to Bob)." in text
    assert "Running low (1): AA batteries (buy 11)." in text
    assert "Warranty expiring within 30 days (1): Drill" in text
    assert "Maintenance overdue (1): Oil change [Drill]." in text
    assert "Maintenance due within 30 days (1): Filter change [Ladder]." in text


def test_maintenance_link_appears_only_when_public_url_is_set(auth_client, app, gid):
    with app.app_context():
        kettle = Item(name="Kettle", group_id=gid)
        db.session.add(kettle)
        db.session.flush()
        db.session.add(MaintenanceEntry(name="Descale", item_id=kettle.id,
                                        scheduled_date=_day(5)))
        db.session.commit()
        # Only a due-soon entry here (no overdue maintenance), so any link in
        # the text is attributable to the new section.
        app.config["PUBLIC_URL"] = ""
        plain = alert_digest(gid, now=NOW)
        app.config["PUBLIC_URL"] = "https://ha.example/api/hassio_ingress/tok"
        linked = alert_digest(gid, now=NOW)
        app.config["PUBLIC_URL"] = ""

    assert "https://" not in plain["text"], "invented a link with no base URL"
    assert "/maintenance" not in plain["text"]
    assert "https://ha.example/api/hassio_ingress/tok/#/maintenance" in linked["text"]