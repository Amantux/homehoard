def test_checkout_and_checkin(auth_client):
    item = auth_client.post("/api/v1/items", json={"name": "Drill"}).get_json()
    assert item["checkedOut"] is False

    out = auth_client.post(
        f"/api/v1/items/{item['id']}/checkout",
        json={"person": "Alex", "due": "2026-07-10", "notes": "for the deck"},
    ).get_json()
    assert out["checkedOut"] is True
    assert out["checkedOutTo"] == "Alex"
    assert out["checkoutDue"].startswith("2026-07-10")

    # Double checkout is rejected.
    dup = auth_client.post(f"/api/v1/items/{item['id']}/checkout", json={"person": "Bo"})
    assert dup.status_code == 409

    back = auth_client.post(f"/api/v1/items/{item['id']}/checkin", json={}).get_json()
    assert back["checkedOut"] is False
    assert back["checkedOutTo"] == ""
    assert len(back["checkoutHistory"]) == 2  # out + in

    # Check-in when already in is rejected.
    assert auth_client.post(f"/api/v1/items/{item['id']}/checkin", json={}).status_code == 409


def test_checkout_then_add_details(auth_client):
    """Instant checkout (empty body) followed by PATCHing the details in."""
    item = auth_client.post("/api/v1/items", json={"name": "Saw"}).get_json()

    # One-click checkout — no details yet.
    out = auth_client.post(f"/api/v1/items/{item['id']}/checkout", json={}).get_json()
    assert out["checkedOut"] is True
    assert out["checkedOutTo"] == ""

    # Add the details afterwards.
    upd = auth_client.patch(
        f"/api/v1/items/{item['id']}/checkout",
        json={"person": "Alex", "due": "2026-07-10", "notes": "for the deck"},
    ).get_json()
    assert upd["checkedOutTo"] == "Alex"
    assert upd["checkoutDue"].startswith("2026-07-10")
    latest_out = next(h for h in upd["checkoutHistory"] if h["action"] == "out")
    assert latest_out["person"] == "Alex"
    assert latest_out["notes"] == "for the deck"

    # Patching when the item isn't checked out is rejected.
    auth_client.post(f"/api/v1/items/{item['id']}/checkin", json={})
    assert auth_client.patch(
        f"/api/v1/items/{item['id']}/checkout", json={"person": "Bo"}
    ).status_code == 409


def test_checkouts_list(auth_client):
    a = auth_client.post("/api/v1/items", json={"name": "A"}).get_json()
    auth_client.post("/api/v1/items", json={"name": "B"})
    auth_client.post(f"/api/v1/items/{a['id']}/checkout", json={"person": "Sam"})

    res = auth_client.get("/api/v1/checkouts").get_json()
    assert res["total"] == 1
    assert res["items"][0]["name"] == "A"
    assert res["items"][0]["checkedOutTo"] == "Sam"


def test_checkout_overdue_flag(auth_client):
    item = auth_client.post("/api/v1/items", json={"name": "Ladder"}).get_json()
    auth_client.post(
        f"/api/v1/items/{item['id']}/checkout",
        json={"person": "Kim", "due": "2020-01-01"},
    )
    res = auth_client.get("/api/v1/checkouts").get_json()
    assert res["items"][0]["overdue"] is True


def test_checkouts_due_soon_flag(auth_client, app):
    """`dueSoon` is computed server-side over the household-local calendar date
    and stays disjoint from `overdue`. Dues are derived from today at runtime
    (no hardcoded dates) and the window comes from the digest's constant."""
    from datetime import timedelta

    from app.services.alerts import CHECKOUT_DUE_SOON_DAYS
    from app.timeutil import to_local, utcnow

    with app.app_context():
        today = to_local(utcnow()).date()

    def _lend(name, days):
        item = auth_client.post("/api/v1/items", json={"name": name}).get_json()
        body = {"person": "Sam"}
        if days is not None:
            body["due"] = (today + timedelta(days=days)).isoformat()
        auth_client.post(f"/api/v1/items/{item['id']}/checkout", json=body)

    _lend("Soon", 2)
    _lend("Edge", CHECKOUT_DUE_SOON_DAYS)  # exactly N days out: still in
    _lend("Late", -1)                      # yesterday: overdue, never due-soon
    _lend("Far", 10)                       # beyond the window: neither flag
    _lend("NoDue", None)                   # no due date: neither flag

    rows = {r["name"]: r for r in auth_client.get("/api/v1/checkouts").get_json()["items"]}
    assert (rows["Soon"]["dueSoon"], rows["Soon"]["overdue"]) == (True, False)
    assert (rows["Edge"]["dueSoon"], rows["Edge"]["overdue"]) == (True, False)
    assert (rows["Late"]["dueSoon"], rows["Late"]["overdue"]) == (False, True)
    assert (rows["Far"]["dueSoon"], rows["Far"]["overdue"]) == (False, False)
    assert (rows["NoDue"]["dueSoon"], rows["NoDue"]["overdue"]) == (False, False)


def test_checkout_requires_auth(client):
    assert client.get("/api/v1/checkouts").status_code == 401


def test_checkouts_overdue_with_aware_now(auth_client):
    """A due given as a date or as an aware instant is flagged by its calendar
    day (report_dates.is_past_due; boundaries in test_overdue_one_rule.py), and
    the list emits checkedOutAt/checkoutDue with an explicit +00:00 offset."""
    import re
    iso_utc = re.compile(r"^\d{4}-\d{2}-\d{2}T[\d:.]+\+00:00$")
    late = auth_client.post("/api/v1/items", json={"name": "Late"}).get_json()
    fine = auth_client.post("/api/v1/items", json={"name": "Fine"}).get_json()
    zulu = auth_client.post("/api/v1/items", json={"name": "Zulu"}).get_json()
    auth_client.post(f"/api/v1/items/{late['id']}/checkout", json={"due": "2000-01-01"})
    auth_client.post(f"/api/v1/items/{fine['id']}/checkout", json={"due": "2999-01-01"})
    auth_client.post(f"/api/v1/items/{zulu['id']}/checkout",
                     json={"due": "2000-01-01T00:00:00Z"})

    rows = {r["name"]: r for r in auth_client.get("/api/v1/checkouts").get_json()["items"]}
    assert rows["Late"]["overdue"] is True
    assert rows["Zulu"]["overdue"] is True
    assert rows["Fine"]["overdue"] is False
    for r in rows.values():
        assert iso_utc.match(r["checkedOutAt"]), r["checkedOutAt"]
        assert iso_utc.match(r["checkoutDue"]), r["checkoutDue"]


H = "/api/v1/items"


def _lent(c, **details):
    item = c.post(H, json={"name": "Drill"}).get_json()
    return c.post(f"{H}/{item['id']}/checkout", json=details).get_json()


def test_undo_check_in_restores_person_date_due_and_history(auth_client):
    out = _lent(auth_client, person="Sam", due="2999-01-01", notes="for the deck")
    back = auth_client.post(f"{H}/{out['id']}/checkin", json={}).get_json()

    r = auth_client.post(f"{H}/{out['id']}/checkin/undo",
                         json={"entryId": back["checkoutHistory"][0]["id"]})

    assert r.status_code == 200, r.get_data(as_text=True)
    again = r.get_json()
    assert again["checkedOut"] is True
    assert again["checkedOutTo"] == "Sam"
    assert again["checkedOutAt"][:19] == out["checkedOutAt"][:19]
    assert again["checkoutDue"] == out["checkoutDue"]
    assert again["checkoutHistory"] == out["checkoutHistory"], "the check-in must leave the history"
    assert [r["name"] for r in auth_client.get("/api/v1/checkouts").get_json()["items"]] == ["Drill"]


def test_a_late_undo_never_touches_another_round(auth_client):
    out = _lent(auth_client, person="Sam")
    url = f"{H}/{out['id']}"
    first = auth_client.post(f"{url}/checkin", json={}).get_json()["checkoutHistory"][0]["id"]

    def undo(entry_id):
        return auth_client.post(f"{url}/checkin/undo", json={"entryId": entry_id})

    assert undo(None).status_code == 409, "without the check-in's id there is nothing to match"
    auth_client.post(f"{url}/checkout", json={"person": "Bo"})
    assert undo(first).status_code == 409  # lent out again
    second = auth_client.post(f"{url}/checkin", json={}).get_json()["checkoutHistory"][0]["id"]
    assert undo(first).status_code == 409  # that check-in is not the last one
    assert auth_client.get(url).get_json()["checkedOut"] is False
    assert undo(second).get_json()["checkedOutTo"] == "Bo"
    assert undo(second).status_code == 409  # twice


def test_a_new_due_day_ends_the_checkout_snooze_and_the_same_day_keeps_it(auth_client):
    """Extend a loan that was snoozed as overdue: the old snooze must not mask the
    new due date going past. A changed name alone keeps it."""
    from datetime import date, timedelta
    out = _lent(auth_client, person="Sam", due="2020-01-01")
    url = f"{H}/{out['id']}/checkout"
    day = (date.today() + timedelta(days=30)).isoformat()
    auth_client.post(f"{url}/snooze", json={"until": day})

    same = auth_client.patch(url, json={"person": "Bo", "due": "2020-01-01"}).get_json()
    assert same["checkoutSnoozedUntil"].startswith(day)
    moved = auth_client.patch(url, json={"due": "2020-02-01"}).get_json()
    assert moved["checkoutSnoozedUntil"] is None


def test_an_item_says_that_its_loan_is_overdue_as_the_list_does(auth_client):
    from datetime import date, timedelta
    item = auth_client.post("/api/v1/items", json={"name": "Drill"}).get_json()
    assert item["overdue"] is False and item["dueSoon"] is False
    url = f"/api/v1/items/{item['id']}/checkout"
    auth_client.post(url, json={})
    for days, flags in ((-1, (True, False)), (0, (False, True)), (60, (False, False))):
        due = (date.today() + timedelta(days=days)).isoformat()
        out = auth_client.patch(url, json={"due": due}).get_json()
        row = auth_client.get("/api/v1/checkouts").get_json()["items"][0]
        assert (out["overdue"], out["dueSoon"]) == (row["overdue"], row["dueSoon"]) == flags, days
