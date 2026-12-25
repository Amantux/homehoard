"""Snooze an attention item: the push surfaces go quiet, the app's lists stay honest.

One predicate (``report_dates.is_snoozed``) decides: a subject whose
``snoozed_until`` — the household-local day it comes back on — is still ahead
of today. The notifier digest and ``/ha/summary`` (and everything read from
them: the sensors, the to-do entity, the daily-digest blueprint, the Dashboard's
Needs-attention card) go quiet on it. The app's own lists keep returning it
WITH ``snoozedUntil`` so nothing disappears silently. Warranties are never
snoozed; vault semantics are untouched.
"""
from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models import Item, MaintenanceEntry
from app.services.alerts import alert_digest
from app.services.report_dates import today_local
from app.services.restock import restock_state, restock_suggestions

# A fixed instant for the digest tests, so "overdue" and "snoozed" never depend
# on the day the suite runs. Stored calendar days are naive UTC midnight.
NOW = datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc)
BACK_ON = datetime(2026, 6, 27)  # the day a NOW-based snooze ends


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def _set_snooze(app, model, obj_id, until, column="snoozed_until"):
    with app.app_context():
        setattr(db.session.get(model, obj_id), column, until)
        db.session.commit()


def _digest(app, gid, now=NOW):
    with app.app_context():
        return alert_digest(gid, now=now)


def _overdue_checkout(c, name="Ladder", due="2020-01-01"):
    item = _item(c, name)
    assert c.post(f"/api/v1/items/{item['id']}/checkout",
                  json={"person": "Sam", "due": due}).status_code == 200
    return item


def _entry(c, item_id, name="Filter change", scheduled="2020-01-01"):
    return c.post(f"/api/v1/items/{item_id}/maintenance",
                  json={"name": name, "scheduledDate": scheduled}).get_json()


def _future_day(app, days=7):
    """A wire day `days` after the household's real today (for the routes)."""
    with app.app_context():
        return (today_local(None) + timedelta(days=days)).isoformat()


# --- the digest goes quiet, and comes back on the day ------------------------

def test_snoozed_subjects_leave_the_digest_and_come_back_on_the_day(auth_client, app, gid):
    low = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    ladder = _overdue_checkout(auth_client)
    furnace = _item(auth_client, "Furnace")
    entry = _entry(auth_client, furnace["id"])

    loud = _digest(app, gid)
    assert loud["counts"]["restock"] == 1
    assert loud["counts"]["overdueCheckouts"] == 1
    assert loud["counts"]["maintenanceOverdue"] == 1

    for model, obj_id, column in ((Item, low["id"], "snoozed_until"),
                                  (Item, ladder["id"], "checkout_snoozed_until"),
                                  (MaintenanceEntry, entry["id"], "snoozed_until")):
        _set_snooze(app, model, obj_id, BACK_ON, column)

    quiet = _digest(app, gid)
    assert quiet["isEmpty"] is True
    assert quiet["text"] == "No HomeHoard alerts."
    # The last quiet day is the day before it comes back.
    assert _digest(app, gid, now=NOW + timedelta(days=6))["isEmpty"] is True

    back = _digest(app, gid, now=NOW + timedelta(days=7))
    assert back["counts"] == {"restock": 1, "overdueCheckouts": 1, "checkoutDueSoon": 0,
                              "warrantyExpiringSoon": 0, "expiringSoon": 0,
                              "maintenanceOverdue": 1}
    for name in ("AA batteries", "Ladder", "Filter change"):
        assert name in back["text"]


def test_a_low_stock_snooze_never_quiets_the_items_expiry(auth_client, app, gid):
    """Expiry has no snooze of its own (yet), and one list's snooze never quiets
    another's alert: quieting the low-stock row of a carton that is going off
    leaves it in the digest's expiring section, reason and all."""
    milk = _item(auth_client, "Milk", quantity=1, minQuantity=4, expiresOn="2026-06-22")
    _set_snooze(app, Item, milk["id"], BACK_ON)

    digest = _digest(app, gid)

    assert digest["counts"]["restock"] == 0
    assert digest["counts"]["expiringSoon"] == 1
    (row,) = digest["expiringSoon"]
    assert row["name"] == "Milk"
    assert row["reason"] == {"rule": "item_expiring_soon",
                             "params": {"days": 30, "expires": "2026-06-22"}}


def test_a_snoozed_checkout_leaves_the_due_soon_section_too(auth_client, app, gid):
    item = _item(auth_client, "Drill")
    auth_client.post(f"/api/v1/items/{item['id']}/checkout",
                     json={"person": "Sam", "due": "2026-06-21"})
    assert _digest(app, gid)["counts"]["checkoutDueSoon"] == 1
    _set_snooze(app, Item, item["id"], BACK_ON, "checkout_snoozed_until")
    assert _digest(app, gid)["counts"]["checkoutDueSoon"] == 0


def test_an_expiring_warranty_is_never_snoozed(auth_client, app, gid):
    item = _item(auth_client, "Router")
    auth_client.put(f"/api/v1/items/{item['id']}",
                    json={"name": "Router", "warrantyExpires": "2026-07-05"})
    _set_snooze(app, Item, item["id"], BACK_ON)
    _set_snooze(app, Item, item["id"], BACK_ON, "checkout_snoozed_until")

    digest = _digest(app, gid)

    assert digest["counts"]["warrantyExpiringSoon"] == 1
    assert "Router" in digest["text"]


# --- /ha/summary: the sensors, blueprint and Dashboard read this --------------

def test_ha_summary_quiets_snoozed_rows_but_keeps_listing_them(auth_client, app):
    low = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    ladder = _overdue_checkout(auth_client)
    furnace = _item(auth_client, "Furnace")
    entry = _entry(auth_client, furnace["id"])
    day = _future_day(app)
    for url in (f"/api/v1/items/{low['id']}/snooze",
                f"/api/v1/items/{ladder['id']}/checkout/snooze",
                f"/api/v1/items/{furnace['id']}/maintenance/{entry['id']}/snooze"):
        assert auth_client.post(url, json={"until": day}).status_code == 200

    s = auth_client.get("/api/v1/ha/summary").get_json()

    # Restock: the to-do feed drops the snoozed consumable.
    assert s["restock"]["count"] == 0 and s["restock"]["items"] == []
    # Checkout: still out (listed, counted), but not flagged — the blueprint
    # and the Dashboard nag on `overdue`.
    [row] = s["checkedOutItems"]
    assert row["overdue"] is False and row["daysOverdue"] == 0
    assert "reason" not in row
    assert row["snoozedUntil"].startswith(day)
    assert s["totals"]["checkedOut"] == 1
    # Maintenance: still open (listed), not counted or flagged overdue.
    assert s["maintenance"]["overdue"] == 0
    [m] = s["maintenance"]["entries"]
    assert m["overdue"] is False and "reason" not in m
    assert m["snoozedUntil"].startswith(day)
    # The calendar is a schedule, not a nag: the job stays on it.
    cal = auth_client.get("/api/v1/ha/calendar").get_json()
    assert any(e["uid"] == f"maintenance-{entry['id']}" for e in cal)

    # Clearing brings every flag back: the filter is the snooze, not the fixture.
    for url in (f"/api/v1/items/{low['id']}/snooze",
                f"/api/v1/items/{ladder['id']}/checkout/snooze",
                f"/api/v1/items/{furnace['id']}/maintenance/{entry['id']}/snooze"):
        assert auth_client.delete(url).status_code == 200
    s = auth_client.get("/api/v1/ha/summary").get_json()
    assert s["restock"]["count"] == 1
    assert s["checkedOutItems"][0]["overdue"] is True
    assert s["maintenance"]["overdue"] == 1


# --- the app's lists stay honest ------------------------------------------------

def test_the_app_lists_keep_snoozed_subjects_carrying_snoozed_until(auth_client, app):
    low = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    ladder = _overdue_checkout(auth_client)
    furnace = _item(auth_client, "Furnace")
    entry = _entry(auth_client, furnace["id"])
    day = _future_day(app)
    auth_client.post(f"/api/v1/items/{low['id']}/snooze", json={"until": day})
    auth_client.post(f"/api/v1/items/{ladder['id']}/checkout/snooze", json={"until": day})
    auth_client.post(f"/api/v1/items/{furnace['id']}/maintenance/{entry['id']}/snooze",
                     json={"until": day})

    rows = auth_client.get("/api/v1/restock").get_json()["items"]
    assert [r["name"] for r in rows] == ["AA batteries"]
    assert rows[0]["snoozedUntil"].startswith(day)
    rows = auth_client.get("/api/v1/checkouts").get_json()["items"]
    assert [(r["name"], r["overdue"]) for r in rows] == [("Ladder", True)]
    assert rows[0]["snoozedUntil"].startswith(day)
    entries = auth_client.get("/api/v1/maintenance").get_json()["entries"]
    assert [e["name"] for e in entries] == ["Filter change"]
    assert entries[0]["snoozedUntil"].startswith(day)


def test_restock_suggestions_default_drops_snoozed_unless_asked(auth_client, app, gid):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    _set_snooze(app, Item, item["id"], BACK_ON)

    with app.app_context():
        assert restock_suggestions(gid, now=NOW) == []
        rows = restock_suggestions(gid, now=NOW, include_snoozed=True)
        assert [r["name"] for r in rows] == ["AA batteries"]
        # restock_state keeps reporting the item low while snoozed: the purchase
        # route validates against it.
        assert restock_state(db.session.get(Item, item["id"]))["isLow"] is True


# --- the write side ------------------------------------------------------------

def test_snooze_set_read_back_and_cleared_idempotently(auth_client, app):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    entry = _entry(auth_client, item["id"])
    day = _future_day(app)
    for url, key in ((f"/api/v1/items/{item['id']}/snooze", "snoozedUntil"),
                     (f"/api/v1/items/{item['id']}/checkout/snooze", "checkoutSnoozedUntil"),
                     (f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze",
                      "snoozedUntil")):
        r = auth_client.post(url, json={"until": day})
        assert r.status_code == 200 and r.get_json()[key].startswith(day)
        for _ in range(2):  # clearing twice: the end state is already the state
            r = auth_client.delete(url)
            assert r.status_code == 200 and r.get_json()[key] is None


def test_snooze_needs_a_calendar_day_after_today(auth_client, app):
    item = _item(auth_client, "AA batteries")
    entry = _entry(auth_client, item["id"])
    today = _future_day(app, 0)
    for url in (f"/api/v1/items/{item['id']}/snooze",
                f"/api/v1/items/{item['id']}/checkout/snooze",
                f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"):
        for bad in ({}, {"until": None}, {"until": "next tuesday"}, {"until": 42},
                    {"until": "2026-02-30"}, {"until": today},
                    {"until": _future_day(app, -1)}, {"until": "9999-12-31"},
                    {"until": _future_day(app, 366)}):
            r = auth_client.post(url, json=bad)
            assert r.status_code == 422, (url, bad)
            assert "until" in r.get_json()["fields"]
    after = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert after["snoozedUntil"] is None and after["checkoutSnoozedUntil"] is None
    # A year out is the furthest a snooze reaches, and it is accepted.
    for url in (f"/api/v1/items/{item['id']}/snooze",
                f"/api/v1/items/{item['id']}/checkout/snooze",
                f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"):
        assert auth_client.post(url, json={"until": _future_day(app, 365)}).status_code == 200


def test_a_hidden_item_cannot_be_snoozed_while_locked(auth_client, app):
    """While locked, a hidden item returns nothing — the snooze routes included:
    a 404 indistinguishable from an absent id, and nothing written."""
    item = _item(auth_client, "Secret Refill", quantity=0, minQuantity=2)
    entry = _entry(auth_client, item["id"])
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    with app.app_context():
        db.session.get(Item, item["id"]).hidden = True
        db.session.commit()
    day = _future_day(app)
    for method, url in (
            ("post", f"/api/v1/items/{item['id']}/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/snooze"),
            ("post", f"/api/v1/items/{item['id']}/checkout/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/checkout/snooze"),
            ("post", f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze")):
        r = getattr(auth_client, method)(url, json={"until": day})
        assert r.status_code == 404, (method, url, r.status_code)
    with app.app_context():
        assert db.session.get(Item, item["id"]).snoozed_until is None
        assert db.session.get(Item, item["id"]).checkout_snoozed_until is None
        assert db.session.get(MaintenanceEntry, entry["id"]).snoozed_until is None


def test_cross_group_snooze_is_a_404_and_touches_nothing(auth_client, app):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    entry = _entry(auth_client, item["id"])
    day = _future_day(app)
    assert auth_client.post(f"/api/v1/items/{item['id']}/snooze",
                            json={"until": day}).status_code == 200
    assert auth_client.post(f"/api/v1/items/{item['id']}/checkout/snooze",
                            json={"until": day}).status_code == 200
    assert auth_client.post(f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze",
                            json={"until": day}).status_code == 200

    other = app.test_client()
    other.post("/api/v1/users/register",
               json={"email": "b@x.com", "password": "pw123456", "name": "B"})
    token = other.post("/api/v1/users/login",
                       json={"username": "b@x.com", "password": "pw123456"}).get_json()["token"]
    hdr = {"Authorization": token}
    for method, url in (
            ("post", f"/api/v1/items/{item['id']}/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/snooze"),
            ("post", f"/api/v1/items/{item['id']}/checkout/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/checkout/snooze"),
            ("post", f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze")):
        r = getattr(other, method)(url, json={"until": _future_day(app, 30)}, headers=hdr)
        assert r.status_code == 404, (method, url, r.status_code)

    assert auth_client.get("/api/v1/restock").get_json()["items"][0]["snoozedUntil"].startswith(day)
    assert auth_client.get(f"/api/v1/items/{item['id']}").get_json()[
        "checkoutSnoozedUntil"].startswith(day)
    assert auth_client.get("/api/v1/maintenance").get_json()["entries"][0][
        "snoozedUntil"].startswith(day)


def test_a_read_only_key_cannot_snooze(client, app):
    client.post("/api/v1/users/register",
                json={"email": "ro@x.com", "password": "pw123456", "name": "X"})
    jwt = client.post("/api/v1/users/login",
                      json={"username": "ro@x.com", "password": "pw123456"}).get_json()["token"]
    read = client.post("/api/v1/tokens", headers={"Authorization": jwt},
                       json={"name": "ro", "scope": "rest", "access": "read"}).get_json()["token"]
    item = client.post("/api/v1/items", json={"name": "AA batteries"},
                       headers={"Authorization": jwt}).get_json()
    entry = client.post(f"/api/v1/items/{item['id']}/maintenance", json={"name": "Filter"},
                        headers={"Authorization": jwt}).get_json()
    for method, url in (
            ("post", f"/api/v1/items/{item['id']}/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/snooze"),
            ("post", f"/api/v1/items/{item['id']}/checkout/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/checkout/snooze"),
            ("post", f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze")):
        r = getattr(client, method)(url, json={"until": _future_day(app)},
                                    headers={"Authorization": f"Bearer {read}"})
        assert r.status_code == 403, (method, url, r.status_code)


# --- acting on a snoozed subject ends the snooze ------------------------------

def test_a_snoozed_item_can_still_be_bought_and_buying_ends_the_snooze(auth_client, app):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    auth_client.post(f"/api/v1/items/{item['id']}/snooze", json={"until": _future_day(app)})

    r = auth_client.post(f"/api/v1/restock/{item['id']}/restocked", json={"quantity": 10})

    assert r.status_code == 200
    after = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert after["quantity"] == 11 and after["snoozedUntil"] is None


def test_check_in_and_a_new_checkout_end_the_snooze(auth_client, app):
    ladder = _overdue_checkout(auth_client)
    url = f"/api/v1/items/{ladder['id']}/checkout/snooze"
    auth_client.post(url, json={"until": _future_day(app)})
    assert auth_client.post(f"/api/v1/items/{ladder['id']}/checkin").get_json()[
        "checkoutSnoozedUntil"] is None

    # A checkout snooze left over from before must not mask a new lend.
    auth_client.post(url, json={"until": _future_day(app)})
    r = auth_client.post(f"/api/v1/items/{ladder['id']}/checkout",
                         json={"person": "Kim", "due": "2020-01-01"})
    assert r.get_json()["checkoutSnoozedUntil"] is None


# --- one list's snooze never quiets another's alert ----------------------------

def test_a_checkout_snooze_and_a_low_stock_snooze_are_independent(auth_client, app, gid):
    """An item can be low AND late at once. Snoozing the late loan (the call the
    Checkouts page makes) must leave its low stock loud, and the other way round;
    lending or returning it must not end the low-stock snooze."""
    item = _item(auth_client, "Propane cylinder", quantity=1, minQuantity=2)
    assert auth_client.post(f"/api/v1/items/{item['id']}/checkout",
                            json={"person": "Sam", "due": "2020-01-01"}).status_code == 200
    day = _future_day(app)

    def counts():
        with app.app_context():
            c = alert_digest(gid)["counts"]
        return c["restock"], c["overdueCheckouts"]

    assert counts() == (1, 1)
    auth_client.post(f"/api/v1/items/{item['id']}/checkout/snooze", json={"until": day})
    assert counts() == (1, 0)
    assert auth_client.get("/api/v1/ha/summary").get_json()["restock"]["count"] == 1
    assert auth_client.get("/api/v1/restock").get_json()["items"][0]["snoozedUntil"] is None

    auth_client.delete(f"/api/v1/items/{item['id']}/checkout/snooze")
    auth_client.post(f"/api/v1/items/{item['id']}/snooze", json={"until": day})
    assert counts() == (0, 1)
    [row] = auth_client.get("/api/v1/checkouts").get_json()["items"]
    assert row["snoozedUntil"] is None
    assert auth_client.get("/api/v1/ha/summary").get_json()["checkedOutItems"][0]["overdue"]

    # Returning it and lending it again end the CHECKOUT snooze only.
    auth_client.post(f"/api/v1/items/{item['id']}/checkin")
    auth_client.post(f"/api/v1/items/{item['id']}/checkout", json={"person": "Kim"})
    after = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert after["snoozedUntil"].startswith(day)


def test_completing_maintenance_ends_the_snooze(auth_client, app):
    item = _item(auth_client, "Furnace")
    entry = _entry(auth_client, item["id"])
    auth_client.post(f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze",
                     json={"until": _future_day(app)})

    r = auth_client.put(f"/api/v1/items/{item['id']}/maintenance/{entry['id']}",
                        json={"completedDate": "2026-06-20", "onlyIfOpen": True})

    assert r.status_code == 200 and r.get_json()["snoozedUntil"] is None


# --- a snooze ends wherever its round ends, not only on the three routes -------

def _stored(app, model, obj_id, column="snoozed_until"):
    with app.app_context():
        return getattr(db.session.get(model, obj_id), column)


def test_the_assistant_check_in_and_check_out_end_the_checkout_snooze(auth_client, app, gid):
    """execute_tool's check_in_item / check_out_item are lends and returns too:
    a snooze for the last borrower's late return must not mask the next one."""
    from app.services.ai.agent import execute_tool

    ladder = _overdue_checkout(auth_client)
    url = f"/api/v1/items/{ladder['id']}/checkout/snooze"
    auth_client.post(url, json={"until": _future_day(app, 60)})
    with app.test_request_context():
        assert execute_tool(gid, "check_in_item", {"name_or_id": ladder["id"]})["ok"]
        db.session.commit()
    assert _stored(app, Item, ladder["id"], "checkout_snoozed_until") is None

    # Lent again by REST, snoozed, then returned and re-lent by the assistant.
    auth_client.post(f"/api/v1/items/{ladder['id']}/checkout",
                     json={"person": "Sam", "due": "2020-01-01"})
    auth_client.post(url, json={"until": _future_day(app, 60)})
    with app.test_request_context():
        db.session.get(Item, ladder["id"]).checked_out = False  # returned off-app
        db.session.commit()
        assert execute_tool(gid, "check_out_item",
                            {"name_or_id": ladder["id"], "person": "Bob",
                             "due": "2020-01-02"})["ok"]
        db.session.commit()
    assert _stored(app, Item, ladder["id"], "checkout_snoozed_until") is None
    with app.app_context():
        assert alert_digest(gid)["counts"]["overdueCheckouts"] == 1


def test_a_refill_through_the_item_form_ends_the_low_stock_snooze(auth_client, app, gid):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    auth_client.post(f"/api/v1/items/{item['id']}/snooze", json={"until": _future_day(app, 60)})

    # An edit that leaves it low (a rename) keeps the snooze: same round.
    r = auth_client.put(f"/api/v1/items/{item['id']}", json={"name": "AA cells"})
    assert r.get_json()["snoozedUntil"] is not None

    r = auth_client.put(f"/api/v1/items/{item['id']}", json={"quantity": 20})
    assert r.status_code == 200 and r.get_json()["snoozedUntil"] is None

    # Used up again: a new round, and the push surfaces say so.
    auth_client.put(f"/api/v1/items/{item['id']}", json={"quantity": 0})
    with app.app_context():
        assert alert_digest(gid)["counts"]["restock"] == 1
    assert auth_client.get("/api/v1/ha/summary").get_json()["restock"]["count"] == 1


def test_a_refill_through_a_placement_ends_the_low_stock_snooze(auth_client, app):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    auth_client.post(f"/api/v1/items/{item['id']}/snooze", json={"until": _future_day(app, 60)})
    [holding] = auth_client.get(f"/api/v1/items/{item['id']}").get_json()["holdings"]

    r = auth_client.put(f"/api/v1/holdings/{holding['id']}", json={"quantity": 2})
    assert r.get_json()["snoozedUntil"] is not None  # still low: still snoozed
    r = auth_client.put(f"/api/v1/holdings/{holding['id']}", json={"quantity": 12})
    assert r.status_code == 200 and r.get_json()["snoozedUntil"] is None


def test_rescheduling_maintenance_ends_its_snooze(auth_client, app, gid):
    furnace = _item(auth_client, "Furnace")
    entry = _entry(auth_client, furnace["id"])
    base = f"/api/v1/items/{furnace['id']}/maintenance/{entry['id']}"
    auth_client.post(f"{base}/snooze", json={"until": _future_day(app, 60)})

    # Re-saving the same day (with or without a time part) is not a reschedule.
    for same in ("2020-01-01", "2020-01-01T00:00:00+00:00"):
        r = auth_client.put(base, json={"name": "Filter change", "scheduledDate": same})
        assert r.get_json()["snoozedUntil"] is not None, same

    r = auth_client.put(base, json={"name": "Filter change", "scheduledDate": "2020-02-01"})
    assert r.status_code == 200 and r.get_json()["snoozedUntil"] is None
    with app.app_context():
        assert alert_digest(gid)["counts"]["maintenanceOverdue"] == 1
