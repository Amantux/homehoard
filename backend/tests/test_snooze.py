"""Per-item snooze on the read side: push surfaces go quiet, app lists stay honest.

One predicate (``timeutil.snooze_active``) decides: a subject whose
``snoozed_until`` is set and still in the future at the evaluation instant.
The notifier digest and ``/ha/summary`` — and everything derived from them
(maintenance_overdue/restock_needed sensor attributes, todo entity, blueprint,
MCP attention counts) — exclude those subjects. The app's lists keep returning
them WITH ``snoozedUntil`` so nothing disappears silently. Warranty-expiring
items are never snoozed; hidden/vault semantics are untouched (a snoozed hidden
item stays excluded for hidden reasons).

The snooze itself is written straight onto the row: the POST/DELETE snooze
endpoints (and the action paths that clear it) are tested below through the
real routes; the read-side tests anchor the column directly — the same way
the vault tests set ``hidden`` directly — so the filter contract stands on
its own.
"""
from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models import Item, MaintenanceEntry
from app.services.alerts import alert_digest
from app.services.restock import restock_suggestions, restock_state
from app.timeutil import iso_utc, snooze_active, utcnow

# A fixed evaluation instant the digest is built around: everything here is
# anchored to it, so "overdue" and "snoozed" never depend on the day the suite
# happens to run. Stored values are naive UTC (how the columns hold them);
# injected `now` values are aware UTC, the shared timeutil convention.
NOW = datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc)
SNOOZED_UNTIL = datetime(2026, 6, 27, 12, 0)  # naive UTC, as stored
UNTIL_WIRE = iso_utc(SNOOZED_UNTIL)  # the same instant as the wire carries it


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def _set_snooze(app, model, obj_id, until):
    with app.app_context():
        db.session.get(model, obj_id).snoozed_until = until
        db.session.commit()


def _digest(app, gid, now=None):
    with app.app_context():
        return alert_digest(gid, now=now)


def _overdue_checkout(c, name="Ladder"):
    item = _item(c, name)
    assert c.post(
        f"/api/v1/items/{item['id']}/checkout",
        json={"person": "Sam", "due": (NOW - timedelta(days=6)).isoformat()},
    ).status_code == 200
    return item


# --- the digest goes quiet ---------------------------------------------------

def test_snoozed_low_item_is_absent_from_the_digest(auth_client, app, gid):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    _set_snooze(app, Item, item["id"], SNOOZED_UNTIL)

    digest = _digest(app, gid, NOW)

    assert digest["isEmpty"] is True
    assert digest["counts"]["restock"] == 0
    assert "AA batteries" not in digest["text"]


def test_snoozed_overdue_checkout_is_absent_from_the_digest(auth_client, app, gid):
    ladder = _overdue_checkout(auth_client)
    _set_snooze(app, Item, ladder["id"], SNOOZED_UNTIL)

    digest = _digest(app, gid, NOW)

    assert digest["counts"]["overdueCheckouts"] == 0
    assert digest["overdueCheckouts"] == []
    assert "Ladder" not in digest["text"]


def test_snoozed_maintenance_is_absent_from_the_digest_and_the_ha_summary(
        auth_client, app, gid):
    """The sensor-attribute proof: /ha/summary feeds the maintenance_overdue
    sensor and MCP's inventory_statistics, so it must agree with the digest —
    and both inherit the single filter in open_maintenance."""
    item = _item(auth_client, "Furnace")
    entry = auth_client.post(
        f"/api/v1/items/{item['id']}/maintenance",
        json={"name": "Filter change", "scheduledDate": "2020-01-01"},
    ).get_json()
    # The summary endpoint evaluates at the REAL now, so the snooze must be
    # live against it — not just against the digest's injected instant.
    _set_snooze(app, MaintenanceEntry, entry["id"], utcnow() + timedelta(days=7))

    digest = _digest(app, gid)
    assert digest["counts"]["maintenanceOverdue"] == 0
    assert "Filter change" not in digest["text"]

    summary = auth_client.get("/api/v1/ha/summary").get_json()
    assert summary["maintenance"]["overdue"] == 0
    assert summary["maintenance"]["entries"] == []

    # Clearing the snooze brings it back: the filter is the snooze, not a
    # broken fixture.
    _set_snooze(app, MaintenanceEntry, entry["id"], None)
    summary = auth_client.get("/api/v1/ha/summary").get_json()
    assert summary["maintenance"]["overdue"] == 1


def test_every_subject_returns_when_its_snooze_expires(auth_client, app, gid):
    """Same three kinds, one fixture: a digest built past snoozed_until brings
    all of them back — expiry, not deletion, ends a snooze."""
    low = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    ladder = _overdue_checkout(auth_client)
    furnace = _item(auth_client, "Furnace")
    entry = auth_client.post(
        f"/api/v1/items/{furnace['id']}/maintenance",
        json={"name": "Filter change", "scheduledDate": "2020-01-01"},
    ).get_json()
    for model, obj_id in ((Item, low["id"]), (Item, ladder["id"]),
                          (MaintenanceEntry, entry["id"])):
        _set_snooze(app, model, obj_id, SNOOZED_UNTIL)

    quiet = _digest(app, gid, NOW - timedelta(hours=1))
    assert quiet["isEmpty"] is True
    assert quiet["text"] == "No HomeHoard alerts."

    loud = _digest(app, gid, SNOOZED_UNTIL + timedelta(hours=1))
    assert loud["isEmpty"] is False
    # The full counts dict, base included: checkoutDueSoon is the digest's
    # third checkout section (due within CHECKOUT_DUE_SOON_DAYS, disjoint from
    # overdue). The Ladder is strictly past due at this instant, so it lands
    # in overdueCheckouts and never in the due-soon window — 0 here.
    assert loud["counts"] == {"restock": 1, "overdueCheckouts": 1,
                              "checkoutDueSoon": 0, "warrantyExpiringSoon": 0,
                              "maintenanceOverdue": 1}
    assert "AA batteries" in loud["text"]
    assert "Ladder" in loud["text"]
    assert "Filter change" in loud["text"]


# --- what snooze must NOT touch ----------------------------------------------

def test_an_expiring_warranty_is_never_snoozed(auth_client, app, gid):
    item = _item(auth_client, "Router")
    soon = (NOW + timedelta(days=15)).replace(tzinfo=None).isoformat()
    auth_client.put(f"/api/v1/items/{item['id']}",
                    json={"name": "Router", "warrantyExpires": soon})
    _set_snooze(app, Item, item["id"], SNOOZED_UNTIL)

    digest = _digest(app, gid, NOW)

    assert digest["counts"]["warrantyExpiringSoon"] == 1
    assert "Router" in digest["text"]
    assert digest["isEmpty"] is False


def test_a_snoozed_hidden_item_stays_out_of_the_digest_for_hidden_reasons(
        auth_client, app, gid):
    """Snooze stacks ON TOP of vault semantics, it never replaces them: the
    digest's never-hidden rule still excludes the item even from an unlocked
    session, while the app's own list (include_snoozed + unlocked) shows it."""
    item = _item(auth_client, "Secret Refill", quantity=0, minQuantity=2)
    _set_snooze(app, Item, item["id"], SNOOZED_UNTIL)
    with app.app_context():
        db.session.get(Item, item["id"]).hidden = True
        db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    assert auth_client.post(
        "/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200

    # The unlock took: this credential can see the item in the app's list.
    assert "Secret Refill" in auth_client.get("/api/v1/restock").get_data(as_text=True)

    digest = _digest(app, gid, NOW)
    assert "Secret Refill" not in digest["text"]
    assert digest["counts"]["restock"] == 0


# --- the service contract ------------------------------------------------------

def test_restock_suggestions_default_drops_snoozed_unless_asked(auth_client, app, gid):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    _set_snooze(app, Item, item["id"], SNOOZED_UNTIL)

    with app.app_context():
        # now injected: the fixture's snooze is anchored to NOW, not the real clock.
        assert restock_suggestions(gid, now=NOW) == []
        rows = restock_suggestions(gid, now=NOW, include_snoozed=True)
        assert [r["name"] for r in rows] == ["AA batteries"]
        assert rows[0]["snoozedUntil"] == iso_utc(SNOOZED_UNTIL)

        # Without the anchor the snooze has expired by the real clock — and an
        # expired snooze is no silence: the subject is back by default.
        assert [r["name"] for r in restock_suggestions(gid)] == ["AA batteries"]

        # restock_state keeps reporting the item low even while snoozed: it
        # feeds the purchase route's validation, which must still accept a
        # snoozed row the user buys from.
        state = restock_state(db.session.get(Item, item["id"]))
        assert state["isLow"] is True
        assert state["snoozedUntil"] == iso_utc(SNOOZED_UNTIL)


def test_a_snoozed_item_can_still_be_marked_bought(auth_client, app, gid):
    """The 422 validation behind the dimmed row: POST /restock/<id>/restocked
    judges restock_state, which keeps isLow true for a snoozed item, so the
    purchase goes through instead of being refused for being snoozed."""
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    _set_snooze(app, Item, item["id"], SNOOZED_UNTIL)

    r = auth_client.post(f"/api/v1/restock/{item['id']}/restocked",
                         json={"quantity": 10})

    assert r.status_code == 200
    on_hand = auth_client.get(f"/api/v1/items/{item['id']}").get_json()["quantity"]
    assert on_hand == 11
    # Restocked past the threshold: off the list for everyone, snooze or not.
    assert auth_client.get("/api/v1/restock").get_json()["items"] == []


# --- the app's lists stay honest ------------------------------------------------

def test_the_app_lists_keep_snoozed_subjects_carrying_snoozed_until(
        auth_client, app, gid):
    low = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    _set_snooze(app, Item, low["id"], SNOOZED_UNTIL)
    rows = auth_client.get("/api/v1/restock").get_json()["items"]
    assert [r["name"] for r in rows] == ["AA batteries"]
    assert rows[0]["snoozedUntil"] == iso_utc(SNOOZED_UNTIL)

    ladder = _overdue_checkout(auth_client)
    _set_snooze(app, Item, ladder["id"], SNOOZED_UNTIL)
    rows = auth_client.get("/api/v1/checkouts").get_json()["items"]
    assert [r["name"] for r in rows] == ["Ladder"]
    assert rows[0]["snoozedUntil"] == iso_utc(SNOOZED_UNTIL)

    furnace = _item(auth_client, "Furnace")
    entry = auth_client.post(
        f"/api/v1/items/{furnace['id']}/maintenance",
        json={"name": "Filter change", "scheduledDate": "2020-01-01"},
    ).get_json()
    _set_snooze(app, MaintenanceEntry, entry["id"], SNOOZED_UNTIL)
    entries = auth_client.get("/api/v1/maintenance").get_json()["entries"]
    assert [e["name"] for e in entries] == ["Filter change"]
    assert entries[0]["snoozedUntil"] == iso_utc(SNOOZED_UNTIL)


# --- the write side: set, clear, validate ----------------------------------

def _entry(c, item_id, name="Filter change"):
    return c.post(f"/api/v1/items/{item_id}/maintenance",
                  json={"name": name, "scheduledDate": "2020-01-01"}).get_json()


def test_item_snooze_set_then_read_back_and_cleared(auth_client):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    url = f"/api/v1/items/{item['id']}/snooze"

    assert auth_client.post(url, json={"until": UNTIL_WIRE}).status_code == 200
    rows = auth_client.get("/api/v1/restock").get_json()["items"]
    assert rows[0]["snoozedUntil"] == UNTIL_WIRE

    assert auth_client.delete(url).status_code == 200
    rows = auth_client.get("/api/v1/restock").get_json()["items"]
    assert rows[0]["snoozedUntil"] is None


def test_maintenance_snooze_set_then_read_back_and_cleared(auth_client):
    item = _item(auth_client, "Furnace")
    entry = _entry(auth_client, item["id"])
    url = f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"

    assert auth_client.post(url, json={"until": UNTIL_WIRE}).status_code == 200
    entries = auth_client.get("/api/v1/maintenance").get_json()["entries"]
    assert entries[0]["snoozedUntil"] == UNTIL_WIRE

    assert auth_client.delete(url).status_code == 200
    entries = auth_client.get("/api/v1/maintenance").get_json()["entries"]
    assert entries[0]["snoozedUntil"] is None


def test_clearing_a_snooze_that_was_never_set_is_idempotent(auth_client):
    """DELETE on a non-snoozed subject succeeds: the end state — NULL — is
    already the state, so there is nothing to fail about."""
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    entry = _entry(auth_client, item["id"])

    r = auth_client.delete(f"/api/v1/items/{item['id']}/snooze")
    assert r.status_code == 200 and r.get_json()["snoozedUntil"] is None
    r = auth_client.delete(
        f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze")
    assert r.status_code == 200 and r.get_json()["snoozedUntil"] is None


def test_snooze_needs_a_parseable_until(auth_client):
    """Missing, null or unparseable `until` is a 4xx — the snooze is never
    written half-specified. Any PARSEABLE instant is fine (see the past-date
    test below): validation is the format, not the horizon."""
    item = _item(auth_client, "AA batteries")
    entry = _entry(auth_client, item["id"])
    for url in (f"/api/v1/items/{item['id']}/snooze",
                f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"):
        for bad in ({}, {"until": None}, {"until": "next tuesday"},
                    {"until": 42}):
            assert auth_client.post(url, json=bad).status_code == 422, (url, bad)


def test_a_past_until_is_accepted_and_expires_immediately(auth_client, app):
    """No max horizon, no server-side presets: a past date stores like any
    other and the subject is back at once — expiry, not rejection, ends it."""
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    past = (utcnow() - timedelta(hours=1)).isoformat()

    r = auth_client.post(f"/api/v1/items/{item['id']}/snooze", json={"until": past})

    assert r.status_code == 200
    rows = auth_client.get("/api/v1/restock").get_json()["items"]
    assert rows[0]["snoozedUntil"] is not None  # the row keeps what was stored
    with app.app_context():
        assert snooze_active(db.session.get(Item, item["id"])) is False


def test_cross_group_snooze_is_a_404_and_touches_nothing(auth_client, app):
    """Another household's id is indistinguishable from an absent one — on
    POST and DELETE, items and maintenance alike — and A's snooze survives
    every probe untouched."""
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    entry = _entry(auth_client, item["id"])
    assert auth_client.post(f"/api/v1/items/{item['id']}/snooze",
                            json={"until": UNTIL_WIRE}).status_code == 200
    assert auth_client.post(
        f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze",
        json={"until": UNTIL_WIRE}).status_code == 200

    other = app.test_client()
    other.post("/api/v1/users/register",
               json={"email": "b@x.com", "password": "pw123456", "name": "B"})
    token = other.post("/api/v1/users/login",
                       json={"username": "b@x.com",
                             "password": "pw123456"}).get_json()["token"]
    hdr = {"Authorization": token}
    for method, url in (
            ("post", f"/api/v1/items/{item['id']}/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/snooze"),
            ("post", f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"),
            ("delete",
             f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze")):
        r = getattr(other, method)(url, json={"until": UNTIL_WIRE}, headers=hdr)
        assert r.status_code == 404, (method, url, r.status_code)

    rows = auth_client.get("/api/v1/restock").get_json()["items"]
    assert rows[0]["snoozedUntil"] == UNTIL_WIRE
    entries = auth_client.get("/api/v1/maintenance").get_json()["entries"]
    assert entries[0]["snoozedUntil"] == UNTIL_WIRE


def test_a_read_only_key_cannot_snooze(client):
    """The central write-scope gating (the before_request hook) covers the new
    routes like every other /api/v1 mutation — there is no bespoke auth to
    forget here, and the probes below prove the inheritance."""
    client.post("/api/v1/users/register",
                json={"email": "ro@x.com", "password": "pw123456", "name": "X"})
    jwt = client.post("/api/v1/users/login",
                      json={"username": "ro@x.com",
                            "password": "pw123456"}).get_json()["token"]
    read = client.post("/api/v1/tokens", headers={"Authorization": jwt},
                       json={"name": "ro", "scope": "rest", "access": "read"}
                       ).get_json()["token"]
    hdr = {"Authorization": f"Bearer {read}"}
    item = client.post("/api/v1/items", json={"name": "AA batteries",
                                              "quantity": 1, "minQuantity": 4},
                       headers={"Authorization": jwt}).get_json()
    entry = client.post(f"/api/v1/items/{item['id']}/maintenance",
                        json={"name": "Filter change"},
                        headers={"Authorization": jwt}).get_json()

    for method, url in (
            ("post", f"/api/v1/items/{item['id']}/snooze"),
            ("delete", f"/api/v1/items/{item['id']}/snooze"),
            ("post",
             f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze"),
            ("delete",
             f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze")):
        r = getattr(client, method)(url, json={"until": UNTIL_WIRE}, headers=hdr)
        assert r.status_code == 403, (method, url, r.status_code)
        assert r.get_json()["error"] == "this API key is read-only"


# --- acting on a snoozed subject ends the snooze ------------------------------

def test_mark_bought_clears_the_snooze_in_the_same_commit(auth_client):
    item = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    assert auth_client.post(f"/api/v1/items/{item['id']}/snooze",
                            json={"until": UNTIL_WIRE}).status_code == 200

    assert auth_client.post(f"/api/v1/restock/{item['id']}/restocked",
                            json={"quantity": 10}).status_code == 200

    after = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert after["snoozedUntil"] is None


def test_check_in_clears_the_snooze(auth_client):
    """Back home, the quiet period is over — a stale snooze must never mask
    the next overdue round. (check_out is deliberately NOT a clearing path.)"""
    ladder = _overdue_checkout(auth_client)
    assert auth_client.post(f"/api/v1/items/{ladder['id']}/snooze",
                            json={"until": UNTIL_WIRE}).status_code == 200

    assert auth_client.post(f"/api/v1/items/{ladder['id']}/checkin").status_code == 200

    after = auth_client.get(f"/api/v1/items/{ladder['id']}").get_json()
    assert after["checkedOut"] is False
    assert after["snoozedUntil"] is None


def test_completing_maintenance_clears_the_snooze(auth_client):
    """The HA onlyIfOpen Done button's shape: one tap completes an open,
    snoozed entry — the transition clears the snooze in the same commit."""
    item = _item(auth_client, "Furnace")
    entry = _entry(auth_client, item["id"])
    assert auth_client.post(
        f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/snooze",
        json={"until": UNTIL_WIRE}).status_code == 200

    r = auth_client.put(
        f"/api/v1/items/{item['id']}/maintenance/{entry['id']}",
        json={"completedDate": UNTIL_WIRE, "onlyIfOpen": True})

    assert r.status_code == 200
    done = r.get_json()
    assert done["completedDate"] == UNTIL_WIRE
    assert done["snoozedUntil"] is None