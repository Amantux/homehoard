"""The notifier digest is actionable: it names what to do AND links where to do it.

Rules pinned here:
* the restock section obeys never-hidden semantics like the rest of the digest —
  a notification outlives the session, so a hidden consumable stays out EVEN
  WHEN the sender is unlocked;
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes;
* checked-out items due back within CHECKOUT_DUE_SOON_DAYS are their own
  section — disjoint from overdue, sorted by due, capped at 10 names;
* every overdue / expiring-warranty / overdue-maintenance row carries its
  structured reason (services/reasons.py), with params that are exactly the
  filter's terms. Low rows pass through the below_minimum reason
  restock_suggestions() already put on them.
"""
from datetime import date, datetime, time, timedelta, timezone

from app.extensions import db
from app.models import Group, Item, MaintenanceEntry
from app.services.alerts import (CHECKOUT_DUE_SOON_DAYS, EXPIRING_SOON_DAYS,
                                 WARRANTY_SOON_DAYS, alert_digest)
from app.services.restock import restock_suggestions
from app.timeutil import to_local, utcnow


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
def _midnight(day):
    """A calendar date in the shape the UI's date input stores: UTC midnight
    (see test_timezone.py / test_local_today.py — the digest compares the
    stored `.date()` against the household's local today, never shifts it)."""
    return datetime.combine(day, time.min)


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
def test_every_digest_row_carries_a_reason_matching_its_filter(app, auth_client, gid):
    """Each section's rows explain themselves with the rule that selected them,
    and the params are exactly the filter's terms. Boundary rows (due today,
    scheduled today, expiring past the window) stay OUT, so the emitted params
    can never contradict why their row is there. counts/text unchanged."""
    now = utcnow()
    with app.app_context():
        today = to_local(now).date()
        db.session.add_all([
            # Overdue lends: due yesterday is overdue; due today is not yet.
            Item(name="Drill", group_id=gid, checked_out=True,
                 checked_out_to="Sam",
                 checkout_due=_midnight(today - timedelta(days=1))),
            Item(name="Ladder", group_id=gid, checked_out=True,
                 checkout_due=_midnight(today)),
            # Warranties: expiring today and in 5 days are "soon"; the day
            # past the window is not.
            Item(name="Kettle", group_id=gid,
                 warranty_expires=_midnight(today)),
            Item(name="Mixer", group_id=gid,
                 warranty_expires=_midnight(today + timedelta(days=5))),
            Item(name="Oven", group_id=gid,
                 warranty_expires=_midnight(
                     today + timedelta(days=WARRANTY_SOON_DAYS + 1))),
            # Maintenance host: one entry scheduled 2 days ago (overdue),
            # one scheduled today (not yet).
            Item(name="Furnace", group_id=gid),
            # Item expiry: three days in is expiring; past the window is not.
            Item(name="Milk", group_id=gid,
                 expires_on=_midnight(today + timedelta(days=3))),
            Item(name="Rice", group_id=gid,
                 expires_on=_midnight(
                     today + timedelta(days=EXPIRING_SOON_DAYS + 1))),
        ])
        db.session.flush()
        furnace = db.session.query(Item).filter_by(name="Furnace").one()
        db.session.add_all([
            MaintenanceEntry(item_id=furnace.id, name="Filter change",
                             scheduled_date=_midnight(today - timedelta(days=2))),
            MaintenanceEntry(item_id=furnace.id, name="Belt check",
                             scheduled_date=_midnight(today)),
        ])
        db.session.commit()

        digest = alert_digest(gid, now=now)

    # Selection and counts are exactly what they were before reasons existed.
    assert digest["counts"] == {"restock": 0, "overdueCheckouts": 1,
                                # Ladder, due today, is due SOON (not overdue).
                                "checkoutDueSoon": 1,
                                "warrantyExpiringSoon": 2,
                                "expiringSoon": 1,
                                "maintenanceOverdue": 1}
    assert digest["isEmpty"] is False

    (checkout,) = digest["overdueCheckouts"]
    assert checkout["name"] == "Drill"
    assert checkout["reason"] == {
        "rule": "overdue_checkout",
        "params": {"due": (today - timedelta(days=1)).isoformat()}}

    warranties = {w["name"]: w for w in digest["warrantyExpiringSoon"]}
    assert set(warranties) == {"Kettle", "Mixer"}
    for row in warranties.values():
        assert row["reason"]["rule"] == "warranty_expiring_soon"
        assert row["reason"]["params"]["days"] == WARRANTY_SOON_DAYS
        # The expires date rides in the params so the formatter can phrase
        # "in N days" vs "today" from the date itself — and it is the row's
        # own expires value, never a second source of truth.
        assert row["reason"]["params"]["expires"] == row["expires"]
        expires = date.fromisoformat(row["reason"]["params"]["expires"])
        assert today <= expires <= today + timedelta(days=WARRANTY_SOON_DAYS)

    (maintenance,) = digest["maintenanceOverdue"]
    assert maintenance["name"] == "Filter change"
    assert maintenance["reason"] == {
        "rule": "maintenance_overdue",
        "params": {"scheduled": (today - timedelta(days=2)).isoformat()}}
    assert maintenance["reason"]["params"]["scheduled"] == maintenance["scheduled"]

    (expiring,) = digest["expiringSoon"]
    assert expiring["name"] == "Milk" and expiring["expired"] is False
    assert expiring["reason"] == {
        "rule": "item_expiring_soon",
        "params": {"days": EXPIRING_SOON_DAYS,
                   "expires": (today + timedelta(days=3)).isoformat()}}
    assert expiring["reason"]["params"]["expires"] == expiring["expires"]


def test_low_rows_pass_the_restock_reason_through(app, auth_client, gid):
    """The digest's low section IS restock_suggestions() output: those rows
    already carry below_minimum from restock_state() (services/restock.py),
    so the digest must pass the reason through, not duplicate the emission.
    Pinned here through the very call alert_digest makes."""
    with app.app_context():
        db.session.add(Item(name="AA batteries", group_id=gid, quantity=1,
                            min_quantity=4, target_quantity=12))
        db.session.commit()

        rows = restock_suggestions(gid, include_hidden=False)
        digest = alert_digest(gid)

    assert digest["counts"]["restock"] == 1
    (row,) = rows
    assert row["reason"] == {"rule": "below_minimum",
                             "params": {"min": 4, "current": 1}}
    # Params consistent with the inclusive low filter, on the row's own values.
    assert row["reason"]["params"]["current"] <= row["threshold"]
