from datetime import datetime, timedelta, timezone

import pytest

from app.extensions import db
from app.models import Item
from app.services.alerts import alert_digest
from app.services.restock import restock_state
from app.timeutil import to_local, utcnow


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def test_summary_shape(auth_client):
    loc = auth_client.post("/api/v1/locations", json={"name": "Garage"}).get_json()
    auth_client.post("/api/v1/bins", json={"name": "Box", "locationId": loc["id"]})
    # An item with a warranty expiring in ~15 days.
    soon = (datetime.utcnow() + timedelta(days=15)).isoformat()
    item = auth_client.post("/api/v1/items", json={"name": "Router"}).get_json()
    auth_client.put(
        f"/api/v1/items/{item['id']}",
        json={"name": "Router", "warrantyExpires": soon, "insured": True,
              "purchasePrice": 100, "quantity": 1},
    )

    s = auth_client.get("/api/v1/ha/summary").get_json()
    assert s["health"] is True
    assert s["totals"]["items"] == 1
    assert s["totals"]["bins"] == 1
    assert s["totals"]["locations"] == 1
    assert s["totals"]["insuredValue"] == 100
    assert s["warrantiesExpiring"]["days30"] == 1
    assert s["warrantiesExpiring"]["items"][0]["name"] == "Router"


def test_summary_maintenance_overdue(auth_client):
    item = auth_client.post("/api/v1/items", json={"name": "Furnace"}).get_json()
    past = (datetime.utcnow() - timedelta(days=3)).isoformat()
    auth_client.post(
        f"/api/v1/items/{item['id']}/maintenance",
        json={"name": "Filter change", "scheduledDate": past},
    )
    s = auth_client.get("/api/v1/ha/summary").get_json()
    assert s["maintenance"]["overdue"] == 1
    assert s["maintenance"]["entries"][0]["overdue"] is True


def test_summary_lists_items_expiring_within_the_digest_window(auth_client):
    """The dashboard's expiring-soon row reads the same helper the notifier
    digest calls, so the two can never disagree about what is expiring."""
    in_window = (datetime.utcnow() + timedelta(days=5)).date().isoformat()
    outside = (datetime.utcnow() + timedelta(days=45)).date().isoformat()
    passed = (datetime.utcnow() - timedelta(days=2)).date().isoformat()
    milk = _item(auth_client, "Milk", expiresOn=in_window)
    _item(auth_client, "Ham", expiresOn=outside)
    yogurt = _item(auth_client, "Yogurt", expiresOn=passed)

    rows = auth_client.get("/api/v1/ha/summary").get_json()["expiringSoon"]

    # The expired one stays listed (and leads), flagged; 45 days out does not.
    assert rows["count"] == 2 and rows["expired"] == 1
    assert rows["items"] == [
        {"id": yogurt["id"], "name": "Yogurt", "expires": passed, "expired": True,
         "where": "Unassigned",
         "reason": {"rule": "item_expired",
                    "params": {"expires": passed, "daysExpired": 2}}},
        {"id": milk["id"], "name": "Milk", "expires": in_window, "expired": False,
         "where": "Unassigned",
         "reason": {"rule": "item_expiring_soon",
                    "params": {"days": 30, "expires": in_window}}},
    ]


def test_calendar_events(auth_client):
    item = auth_client.post("/api/v1/items", json={"name": "TV"}).get_json()
    exp = (datetime.utcnow() + timedelta(days=40)).isoformat()
    auth_client.put(
        f"/api/v1/items/{item['id']}",
        json={"name": "TV", "warrantyExpires": exp},
    )
    events = auth_client.get("/api/v1/ha/calendar").get_json()
    assert any(e["category"] == "warranty" and "TV" in e["summary"] for e in events)
    # each event has start/end for an all-day calendar entry
    assert all("start" in e and "end" in e for e in events)


def test_ha_requires_auth(client):
    assert client.get("/api/v1/ha/summary").status_code == 401


# --- what Home Assistant keeps ------------------------------------------------

def test_hidden_items_stay_out_of_every_list_ha_keeps_even_unlocked(auth_client, app):
    """These lists outlive any unlock: HA keeps them in sensor attributes and history,
    and the digest blueprint puts them on a phone. The integration's credential can be
    the unlocked one (the MCP server shares it), so a lock check is not enough."""
    soon = (datetime.utcnow() + timedelta(days=15)).isoformat()
    for name in ("AA batteries", "Secret Refill"):
        item = _item(auth_client, name, quantity=1, minQuantity=4, warrantyExpires=soon)
        assert auth_client.post(f"/api/v1/items/{item['id']}/checkout", json={}).status_code == 200
        auth_client.post(f"/api/v1/items/{item['id']}/maintenance",
                         json={"name": f"Service {name}", "scheduledDate": "2020-01-01"})
        if name == "Secret Refill":
            with app.app_context():
                db.session.get(Item, item["id"]).hidden = True
                db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    assert auth_client.post(
        "/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200
    # The unlock took: the app itself shows the hidden item to this credential.
    assert "Secret Refill" in auth_client.get("/api/v1/restock").get_data(as_text=True)

    r = auth_client.get("/api/v1/ha/summary")
    summary = r.get_json()

    assert "Secret Refill" not in r.get_data(as_text=True)
    for rows in (summary["restock"]["items"], summary["recentItems"],
                 summary["checkedOutItems"], summary["warrantiesExpiring"]["items"]):
        assert [x["name"] for x in rows] == ["AA batteries"]
    assert [x["name"] for x in summary["maintenance"]["entries"]] == ["Service AA batteries"]
    assert summary["restock"]["count"] == 1
    assert summary["totals"]["checkedOut"] == 1


@pytest.mark.parametrize("gone", [{"archived": True}, {"soldDate": "2026-01-01", "soldTo": "Bob"}])
def test_what_the_household_no_longer_keeps_is_not_reported(auth_client, app, gid, gone):
    """It used to nag every morning, with a live button, about things already gone."""
    item = _item(auth_client, "Old fridge", quantity=0, minQuantity=1)
    auth_client.post(f"/api/v1/items/{item['id']}/maintenance",
                     json={"name": "Descale", "scheduledDate": "2020-01-01"})
    summary = auth_client.get("/api/v1/ha/summary").get_json()
    assert summary["restock"]["count"] == 1 and summary["maintenance"]["overdue"] == 1

    assert auth_client.patch(f"/api/v1/items/{item['id']}", json=gone).status_code == 200

    summary = auth_client.get("/api/v1/ha/summary").get_json()
    assert summary["restock"] == {"count": 0, "items": []}
    assert summary["maintenance"]["overdue"] == 0 and summary["maintenance"]["entries"] == []
    assert auth_client.get("/api/v1/restock").get_json()["items"] == []
    assert auth_client.get("/api/v1/ha/calendar").get_json() == []
    with app.app_context():
        assert alert_digest(gid)["isEmpty"] is True
        assert restock_state(db.session.get(Item, item["id"]))["isLow"] is False


def test_summary_says_which_items_a_one_tap_restock_would_take(auth_client):
    """The digest offers "Bought" only where it would work: an item kept in several
    places has no single placement to add to, so that button would do nothing."""
    loc = auth_client.post("/api/v1/locations", json={"name": "Kitchen"}).get_json()
    one = _item(auth_client, "AA batteries", quantity=1, minQuantity=4)
    two = _item(auth_client, "Paint", quantity=1, minQuantity=4)
    auth_client.post(f"/api/v1/items/{two['id']}/holdings",
                     json={"locationId": loc["id"], "quantity": 1})

    rows = {r["id"]: r for r in
            auth_client.get("/api/v1/ha/summary").get_json()["restock"]["items"]}

    assert rows[one["id"]]["oneTap"] is True
    assert rows[two["id"]]["oneTap"] is False


def test_summary_carries_what_the_digest_blueprint_reads(auth_client):
    """The fields blueprints/automation/homehoard/ builds its message and buttons from."""
    item = _item(auth_client, "Furnace", quantity=1, minQuantity=4, targetQuantity=8)
    entry = auth_client.post(
        f"/api/v1/items/{item['id']}/maintenance",
        json={"name": "Filter change", "scheduledDate": "2020-01-01"},
    ).get_json()

    summary = auth_client.get("/api/v1/ha/summary").get_json()

    assert summary["restock"]["items"] == [{
        "id": item["id"], "name": "Furnace", "onHand": 1, "suggestedQuantity": 7,
        "oneTap": True,
        # Low rows explain themselves here exactly as on GET /restock.
        "reason": {"rule": "below_minimum", "params": {"min": 4, "current": 1}},
    }]
    row = summary["maintenance"]["entries"][0]
    assert (row["id"], row["itemId"], row["name"], row["itemName"], row["overdue"]) == (
        entry["id"], item["id"], "Filter change", "Furnace", True)


def test_summary_days_overdue_counts_whole_days_past_due(auth_client, monkeypatch):
    """The digest blueprint prints "- {daysOverdue}d overdue" from this field and
    ranks the most overdue checkouts by it; the payload carries no due date, so
    it cannot compute the count itself. Whole calendar days past the due date,
    0 when not overdue (or never given a due date)."""
    import app.api.ha as ha
    # Freeze the household's "today" so the exact day counts are asserted.
    monkeypatch.setattr(
        ha, "utcnow", lambda: datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    late = _item(auth_client, "Ladder")
    auth_client.post(f"/api/v1/items/{late['id']}/checkout",
                     json={"person": "Sam", "due": "2026-06-12"})
    open_ended = _item(auth_client, "Drill")
    auth_client.post(f"/api/v1/items/{open_ended['id']}/checkout",
                     json={"person": "Bo"})
    future = _item(auth_client, "Saw")
    auth_client.post(f"/api/v1/items/{future['id']}/checkout",
                     json={"person": "Al", "due": "2026-06-20"})

    rows = {r["id"]: r for r in
            auth_client.get("/api/v1/ha/summary").get_json()["checkedOutItems"]}

    assert set(rows[late["id"]]) == {"id", "name", "to", "overdue", "daysOverdue", "reason",
                                     "snoozedUntil"}
    assert rows[late["id"]]["overdue"] is True
    assert rows[late["id"]]["daysOverdue"] == 3
    assert rows[open_ended["id"]]["overdue"] is False
    assert rows[open_ended["id"]]["daysOverdue"] == 0
    assert rows[future["id"]]["overdue"] is False
    assert rows[future["id"]]["daysOverdue"] == 0


# --- flagged rows explain themselves -----------------------------------------
#
# The summary flags rows in three places: the 90-day warranty window, overdue
# maintenance entries and overdue checkouts. Each flagged row carries the
# structured reason that flagged it (services/reasons.py), built where the flag
# is computed, with params equal to the filter's own terms. Additive: row
# selection, counts and the blueprint-facing shapes are untouched, and the
# unflagged rows of the two full lists carry no reason at all.


def _local_today(app):
    """The household's local today — the same value summary() filters on."""
    with app.app_context():
        return to_local(utcnow()).date()


def test_summary_flagged_rows_carry_the_reason_that_flagged_them(auth_client, app):
    today = _local_today(app)

    # A warranty expiring in 40 days: inside the 90-day window, outside 30.
    _item(auth_client, "Kettle",
          warrantyExpires=(today + timedelta(days=40)).isoformat())
    # Maintenance three days past due.
    filter_item = _item(auth_client, "Filter")
    auth_client.post(
        f"/api/v1/items/{filter_item['id']}/maintenance",
        json={"name": "Replace filter",
              "scheduledDate": (today - timedelta(days=3)).isoformat()},
    )
    # Checked out two days past its due date.
    drill = _item(auth_client, "Drill")
    auth_client.post(
        f"/api/v1/items/{drill['id']}/checkout",
        json={"person": "Sam", "due": (today - timedelta(days=2)).isoformat()},
    )

    s = auth_client.get("/api/v1/ha/summary").get_json()

    # The 90-day filter selected the warranty row, so the row carries its rule
    # with the window and the row's own expiry date; counts unchanged.
    w = s["warrantiesExpiring"]
    assert (w["days30"], w["days90"]) == (0, 1)
    row = w["items"][0]
    assert row["reason"] == {
        "rule": "warranty_expiring_soon",
        "params": {"days": 90,
                   "expires": (today + timedelta(days=40)).isoformat()},
    }
    assert row["reason"]["params"]["expires"] == row["expires"]

    # The overdue maintenance entry explains itself with the scheduled date and
    # the day count that made it overdue; the entry's own fields agree.
    entry = s["maintenance"]["entries"][0]
    assert entry["overdue"] is True
    assert entry["reason"] == {
        "rule": "maintenance_overdue",
        "params": {"scheduled": (today - timedelta(days=3)).isoformat(),
                   "daysOverdue": 3},
    }
    assert entry["reason"]["params"]["scheduled"] == entry["scheduled"]
    assert s["maintenance"]["overdue"] == 1  # count unchanged

    # The overdue checkout explains itself with the due date and days past it.
    lent = s["checkedOutItems"][0]
    assert lent["overdue"] is True
    assert lent["reason"] == {
        "rule": "overdue_checkout",
        "params": {"due": (today - timedelta(days=2)).isoformat(),
                   "daysOverdue": 2},
    }


def test_summary_unflagged_rows_carry_no_reason_and_still_serialize(auth_client, app):
    today = _local_today(app)

    # A warranty outside the 90-day window: not listed at all — reasons never
    # add or remove rows.
    _item(auth_client, "Far off",
          warrantyExpires=(today + timedelta(days=91)).isoformat())
    # Maintenance scheduled today and in 5 days: both in the full list, neither
    # overdue (the flag is strictly "before today").
    for name, when in (("Today job", today), ("Later job", today + timedelta(days=5))):
        item = _item(auth_client, name)
        auth_client.post(
            f"/api/v1/items/{item['id']}/maintenance",
            json={"name": name, "scheduledDate": when.isoformat()},
        )
    # Checked out with no due date, and due today: neither is overdue.
    loose = _item(auth_client, "No due date")
    auth_client.post(f"/api/v1/items/{loose['id']}/checkout", json={"person": "Sam"})
    due_today = _item(auth_client, "Due today")
    auth_client.post(
        f"/api/v1/items/{due_today['id']}/checkout",
        json={"person": "Kim", "due": today.isoformat()},
    )

    s = auth_client.get("/api/v1/ha/summary").get_json()

    # The full lists still serialize with exactly their documented keys: no
    # reason on an unflagged row, nothing added or removed.
    entries = s["maintenance"]["entries"]
    assert {e["name"] for e in entries} == {"Today job", "Later job"}
    for e in entries:
        assert e["overdue"] is False
        assert "reason" not in e
        assert set(e) == {"id", "name", "itemId", "itemName", "scheduled", "overdue",
                          "snoozedUntil"}
    assert s["maintenance"]["overdue"] == 0
    assert s["maintenance"]["upcoming30"] == 2

    checkouts = s["checkedOutItems"]
    assert len(checkouts) == 2
    for c in checkouts:
        assert c["overdue"] is False
        assert "reason" not in c
        assert set(c) == {"id", "name", "to", "overdue", "daysOverdue", "snoozedUntil"}

    w = s["warrantiesExpiring"]
    assert (w["days30"], w["days90"]) == (0, 0)
    assert w["items"] == []


# --- the one-tap contract -----------------------------------------------------
#
# Against the real POST /restock/<id>/restocked, because the integration's own tests
# have to mock it and so can't notice every Bought button being dead. That route
# ships in PR #71, so on a branch without it these fail with a 405. That is on
# purpose: the blueprint goes live by URL the moment it merges, so it must not land
# before the route does.

def _shown(c, item_id):
    """The digest's row for this item: what its notification would say."""
    rows = c.get("/api/v1/ha/summary").get_json()["restock"]["items"]
    return next((r for r in rows if r["id"] == item_id), None)


def _tap_bought(c, item_id, quantity):
    """What a Bought button sends."""
    return c.post(f"/api/v1/restock/{item_id}/restocked", json={"quantity": quantity})


def _tap_bought_with_date(c, item_id, quantity, expires_on):
    """A Bought tap that also names a fresh expiry date (the optional field)."""
    return c.post(f"/api/v1/restock/{item_id}/restocked",
                  json={"quantity": quantity, "expiresOn": expires_on})


def _on_hand(c, item_id):
    return c.get(f"/api/v1/items/{item_id}").get_json()["quantity"]


def test_one_tap_says_what_the_restock_route_will_do(auth_client):
    loc = auth_client.post("/api/v1/locations", json={"name": "Kitchen"}).get_json()
    one = _item(auth_client, "AA batteries", quantity=1, minQuantity=4, targetQuantity=8)
    two = _item(auth_client, "Paint", quantity=1, minQuantity=4, targetQuantity=8)
    auth_client.post(f"/api/v1/items/{two['id']}/holdings",
                     json={"locationId": loc["id"], "quantity": 1})

    row = _shown(auth_client, one["id"])
    assert row["oneTap"] is True
    assert _tap_bought(auth_client, one["id"], row["suggestedQuantity"]).status_code == 200

    row = _shown(auth_client, two["id"])
    assert row["oneTap"] is False
    assert _tap_bought(auth_client, two["id"], row["suggestedQuantity"]).status_code == 409


def test_a_tap_adds_the_number_the_notification_showed(auth_client):
    """Usage recorded after the digest went out changes today's suggestion, not what
    the person bought. Writing the suggestion at tap time took this count to 12."""
    item = _item(auth_client, "Cells", quantity=9, minQuantity=10, targetQuantity=12)
    shown = _shown(auth_client, item["id"])["suggestedQuantity"]
    assert shown == 3
    auth_client.patch(f"/api/v1/items/{item['id']}", json={"quantity": 0})

    r = _tap_bought(auth_client, item["id"], shown)

    assert r.status_code == 200
    assert r.get_json()["bought"] == 3 and r.get_json()["previousOnHand"] == 0
    assert _on_hand(auth_client, item["id"]) == 3


@pytest.mark.parametrize("policy", [
    {"minQuantity": 2},                             # no target
    {"minQuantity": 2, "targetQuantity": 2},        # target at the threshold
    {"minQuantity": 2, "targetQuantity": 8},        # a real target
])
def test_buying_what_the_digest_said_clears_the_item_and_a_second_phone_is_refused(
    auth_client, policy
):
    """The documented notify group gives a second phone the same live button: it must
    not add stock nobody bought, or leave someone being told to "buy 1" tomorrow."""
    item = _item(auth_client, "Bags", quantity=0, **policy)
    shown = _shown(auth_client, item["id"])["suggestedQuantity"]

    assert _tap_bought(auth_client, item["id"], shown).status_code == 200
    assert _shown(auth_client, item["id"]) is None
    on_hand = _on_hand(auth_client, item["id"])

    assert _tap_bought(auth_client, item["id"], shown).status_code == 422
    assert _on_hand(auth_client, item["id"]) == on_hand


@pytest.mark.parametrize("gone", [{"archived": True}, {"soldDate": "2026-01-01"}])
def test_a_tap_on_something_gone_since_the_digest_is_refused(auth_client, gone):
    item = _item(auth_client, "Mower oil", quantity=0, minQuantity=1)
    shown = _shown(auth_client, item["id"])["suggestedQuantity"]
    auth_client.patch(f"/api/v1/items/{item['id']}", json=gone)

    assert _tap_bought(auth_client, item["id"], shown).status_code == 422
    assert _on_hand(auth_client, item["id"]) == 0


def test_a_tap_with_a_fresh_date_moves_the_item_out_of_the_digest_window(auth_client):
    """The regression this field exists for: milk bought today kept last week's
    expiry, so the expiring-soon digest went on flagging stock that was just
    replaced. The summary reads the same expiry helper the notifier digest
    calls, so the item leaving expiringSoon here stands in for the next digest:
    the quantity only rises and just the date moved outside the window, so a
    tap that ignored the field would leave the item listed."""
    soon = (datetime.utcnow() + timedelta(days=5)).date().isoformat()
    fresh = (datetime.utcnow() + timedelta(days=45)).date().isoformat()
    item = _item(auth_client, "Milk", quantity=1, minQuantity=4, targetQuantity=8,
                 expiresOn=soon)

    rows = auth_client.get("/api/v1/ha/summary").get_json()["expiringSoon"]
    assert any(r["id"] == item["id"] for r in rows["items"])

    r = _tap_bought_with_date(auth_client, item["id"], 3, fresh)

    assert r.status_code == 200
    body = r.get_json()
    assert body["expiresOn"] == fresh and body["isExpiringSoon"] is False
    assert body["bought"] == 3 and body["previousOnHand"] == 1

    rows = auth_client.get("/api/v1/ha/summary").get_json()["expiringSoon"]
    assert all(x["id"] != item["id"] for x in rows["items"])


def test_a_tap_without_a_date_keeps_the_stored_expiry(auth_client):
    """The HA one-tap posts {quantity} only, so a tap that names no date must
    leave the stored one alone."""
    soon = (datetime.utcnow() + timedelta(days=5)).date().isoformat()
    item = _item(auth_client, "Milk", quantity=1, minQuantity=4, expiresOn=soon)

    r = _tap_bought(auth_client, item["id"], 3)

    assert r.status_code == 200
    assert r.get_json()["expiresOn"] == soon
    assert _on_hand(auth_client, item["id"]) == 4


@pytest.mark.parametrize("value", [None, ""])
def test_a_tap_with_a_null_or_empty_date_keeps_the_stored_expiry(auth_client, value):
    """On this route null and empty mean "no fresh date given" — unlike the
    item write path, where an explicit null clears. A tap must never destroy
    the date it is meant to refresh."""
    soon = (datetime.utcnow() + timedelta(days=5)).date().isoformat()
    item = _item(auth_client, "Milk", quantity=1, minQuantity=4, expiresOn=soon)

    r = _tap_bought_with_date(auth_client, item["id"], 3, value)

    assert r.status_code == 200
    assert r.get_json()["expiresOn"] == soon
    after = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert after["expiresOn"].startswith(soon) and after["quantity"] == 4


def test_a_tap_with_a_garbage_date_writes_nothing(auth_client, app):
    """The strongest no-write proof: the item is snoozed first, and a rejected
    tap must leave quantity, date and snooze untouched — the date 422 fires
    before ensure_holding, and the refusal rolls the row lock back."""
    soon = (datetime.utcnow() + timedelta(days=5)).date().isoformat()
    item = _item(auth_client, "Milk", quantity=1, minQuantity=4, expiresOn=soon)
    auth_client.post(f"/api/v1/items/{item['id']}/snooze",
                     json={"until": (_local_today(app) + timedelta(days=7)).isoformat()})

    r = _tap_bought_with_date(auth_client, item["id"], 3, "not-a-date")

    assert r.status_code == 422
    assert r.get_json()["error"] == "expiresOn must be a calendar date (YYYY-MM-DD)."
    after = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert after["quantity"] == 1
    assert after["expiresOn"].startswith(soon)
    assert after["snoozedUntil"] is not None


def test_a_multi_placement_tap_is_refused_before_the_date_is_read(auth_client):
    """The 409 fires before the body is read, so a garbage date cannot turn it
    into a 422 — and nothing is written."""
    loc = auth_client.post("/api/v1/locations", json={"name": "Kitchen"}).get_json()
    soon = (datetime.utcnow() + timedelta(days=5)).date().isoformat()
    item = _item(auth_client, "Paint", quantity=1, minQuantity=4, expiresOn=soon)
    auth_client.post(f"/api/v1/items/{item['id']}/holdings",
                     json={"locationId": loc["id"], "quantity": 1})
    before = _on_hand(auth_client, item["id"])

    r = _tap_bought_with_date(auth_client, item["id"], 3, "not-a-date")

    assert r.status_code == 409
    assert "several places" in r.get_json()["error"]
    after = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert after["quantity"] == before and after["expiresOn"].startswith(soon)


@pytest.mark.parametrize("kw, refused", [
    ({}, "Min quantity"),                                  # no policy at all
    ({"quantity": 10, "minQuantity": 4}, "no longer low"),  # bought up since the digest
])
def test_an_item_off_the_list_is_refused_before_the_date_is_read(auth_client, kw,
                                                                refused):
    """The not-on-list 422s fire before the body is read: the date is never
    parsed, so a garbage date cannot change which refusal answers."""
    soon = (datetime.utcnow() + timedelta(days=5)).date().isoformat()
    item = _item(auth_client, "Couch", expiresOn=soon, **kw)

    r = _tap_bought_with_date(auth_client, item["id"], 3, "not-a-date")

    assert r.status_code == 422 and refused in r.get_json()["error"]
    after = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert after["expiresOn"].startswith(soon)


@pytest.mark.parametrize("suffix", ["T12:00:00", "T12:00:00Z"])
def test_a_tap_accepts_the_datetime_shapes_the_item_form_accepts(auth_client, suffix):
    """The tap parses expiresOn with the write path's own parser, so a time
    part and a Z suffix land exactly as they do on the item form."""
    day = (datetime.utcnow() + timedelta(days=45)).date().isoformat()
    soon = (datetime.utcnow() + timedelta(days=5)).date().isoformat()
    item = _item(auth_client, "Milk", quantity=1, minQuantity=4, expiresOn=soon)

    r = _tap_bought_with_date(auth_client, item["id"], 3, day + suffix)

    assert r.status_code == 200
    assert r.get_json()["expiresOn"] == day
    stored = auth_client.get(f"/api/v1/items/{item['id']}").get_json()["expiresOn"]
    assert stored.startswith(day)
