"""The notifier digest is actionable: it names what to do AND links where to do it.

Rules pinned here:
* the restock section obeys never-hidden semantics like the rest of the digest —
  a notification outlives the session, so a hidden consumable stays out EVEN
  WHEN the sender is unlocked;
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes;
* every row of every section carries its structured reason (services/reasons.py),
  with params that are exactly the filter's terms — a row can never appear
  without the reason that selected it, and the reason can never contradict it.
  Low rows are the exception by design: restock_suggestions() rows already
  carry below_minimum, and the digest passes them through without re-explaining.
"""
from datetime import date, datetime, time, timedelta

from app.extensions import db
from app.models import Group, Item, MaintenanceEntry
from app.services.alerts import WARRANTY_SOON_DAYS, alert_digest
from app.services.restock import restock_suggestions
from app.timeutil import to_local, utcnow


def _gid(app):
    with app.app_context():
        return db.session.query(Group).first().id


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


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
                                "warrantyExpiringSoon": 2,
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
