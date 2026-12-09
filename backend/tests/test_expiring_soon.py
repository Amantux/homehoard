"""The digest's "Expiring soon" section and the restock rows' expiry flags.

Pinned rules (mirroring the warranty block, section for section):
* the window is inclusive both ends — [today, today + EXPIRING_SOON_DAYS] —
  and an expiry that has already passed drops out;
* never-hidden semantics: a hidden item's name never reaches a notification,
  even when the sending session is vault-unlocked;
* group isolation: a household's digest never lists another household's items;
* every structured row resolves back to a live, in-window DB item;
* restock_state grows expiresOn/isExpiringSoon without changing its policy
  contract: an item with no min_quantity still has no restock state at all.

`alert_digest` and `restock_state` both take an injectable `now`, so the
calendar-date boundaries are deterministic; the default app fixture's zone is
UTC, so local "today" is the frozen instant's UTC date.
"""
from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models import Group, Item, User
from app.services.alerts import EXPIRING_SOON_DAYS, alert_digest
from app.services.restock import restock_state

# Noon UTC with the default TZ=UTC: the household's "today" is 2026-03-01.
NOW = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
TODAY = NOW.date()


def _gid(app):
    with app.app_context():
        return db.session.query(Group).first().id


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def _add(app, gid, name, **kw):
    """An item straight to the DB — expires_on is a calendar date stored as UTC
    midnight, so the tests build it the way the UI's date input saves it."""
    with app.app_context():
        item = Item(name=name, group_id=gid, **kw)
        db.session.add(item)
        db.session.commit()
        return item.id


def _midnight(day):
    return datetime.combine(day, datetime.min.time())


# ---- the digest section ------------------------------------------------------

def test_expiry_window_is_inclusive_and_past_dates_drop_out(auth_client, app):
    gid = _gid(app)
    today_id = _add(app, gid, "Yogurt", expires_on=_midnight(TODAY))
    last_day = TODAY + timedelta(days=EXPIRING_SOON_DAYS)
    last_id = _add(app, gid, "Milk", expires_on=_midnight(last_day))
    _add(app, gid, "Cream", expires_on=_midnight(last_day + timedelta(days=1)))
    _add(app, gid, "Juice", expires_on=_midnight(TODAY - timedelta(days=1)))

    with app.app_context():
        digest = alert_digest(gid, now=NOW)

    assert digest["counts"]["expiringSoon"] == 2
    rows = digest["expiringSoon"]
    # Sorted by expiry: the one expiring today leads.
    assert [(r["id"], r["name"], r["expires"]) for r in rows] == [
        (today_id, "Yogurt", TODAY.isoformat()),
        (last_id, "Milk", last_day.isoformat()),
    ]
    assert f"Expiring soon (2): Yogurt — {TODAY.isoformat()}, " \
           f"Milk — {last_day.isoformat()}" in digest["text"]
    assert "Cream" not in digest["text"] and "Juice" not in digest["text"]


def test_any_item_with_an_expiry_qualifies_not_only_consumables(auth_client, app):
    """No min_quantity precondition: a perishable the household does not track
    as a consumable still deserves the alert."""
    gid = _gid(app)
    _add(app, gid, "Medicine", expires_on=_midnight(TODAY))  # no minQuantity

    with app.app_context():
        digest = alert_digest(gid, now=NOW)

    assert digest["counts"]["expiringSoon"] == 1
    assert digest["counts"]["restock"] == 0


def test_sold_and_archived_items_stop_nagging(auth_client, app):
    gid = _gid(app)
    _add(app, gid, "Sold cream", expires_on=_midnight(TODAY),
         sold_date=datetime(2026, 2, 1))
    _add(app, gid, "Archived cream", expires_on=_midnight(TODAY), archived=True)

    with app.app_context():
        digest = alert_digest(gid, now=NOW)

    assert digest["counts"]["expiringSoon"] == 0
    assert "cream" not in digest["text"]


def test_hidden_item_never_reaches_expiring_soon_even_unlocked(auth_client, app):
    it = _item(auth_client, "Secret Salve", expiresOn=(TODAY + timedelta(days=3)).isoformat())
    with app.app_context():
        db.session.get(Item, it["id"]).hidden = True
        db.session.commit()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert "Secret Salve" not in digest["text"]
    assert all(r["name"] != "Secret Salve" for r in digest["expiringSoon"])
    assert digest["counts"]["expiringSoon"] == 0
    assert digest["isEmpty"] is True


def test_a_households_digest_never_lists_anothers_items(auth_client, app, client):
    gid_a = _gid(app)
    _add(app, gid_a, "Mine", expires_on=_midnight(TODAY))
    client.post("/api/v1/users/register",
                json={"email": "b@b.com", "password": "password", "name": "B"})
    with app.app_context():
        gid_b = db.session.query(User).filter_by(email="b@b.com").first().group_id
        _add(app, gid_b, "Theirs", expires_on=_midnight(TODAY))
        digest_b = alert_digest(gid_b, now=NOW)
        digest_a = alert_digest(gid_a, now=NOW)

    assert [r["name"] for r in digest_b["expiringSoon"]] == ["Theirs"]
    assert "Mine" not in digest_b["text"]
    assert [r["name"] for r in digest_a["expiringSoon"]] == ["Mine"]


def test_every_expiring_row_resolves_to_a_live_in_window_item(auth_client, app):
    """Integrity: the structured rows are not a parallel truth — each one names
    a real item of this group that is kept, visible, and inside the window."""
    gid = _gid(app)
    live = [_add(app, gid, f"Row {n}",
                 expires_on=_midnight(TODAY + timedelta(days=off)))
            for n, off in enumerate([0, 1, EXPIRING_SOON_DAYS])]
    _add(app, gid, "Sold", expires_on=_midnight(TODAY),
         sold_date=datetime(2026, 2, 1))
    _add(app, gid, "Archived", expires_on=_midnight(TODAY), archived=True)

    with app.app_context():
        digest = alert_digest(gid, now=NOW)
        for row in digest["expiringSoon"]:
            item = db.session.get(Item, row["id"])
            assert item is not None, "row names an item that does not exist"
            assert item.group_id == gid
            assert not item.hidden and item.sold_date is None and not item.archived
            assert TODAY <= item.expires_on.date() <= TODAY + timedelta(days=EXPIRING_SOON_DAYS)
            assert row["expires"] == item.expires_on.date().isoformat()

    assert {r["id"] for r in digest["expiringSoon"]} == set(live)


def test_the_expiring_line_follows_the_warranty_line_without_a_link(auth_client, app):
    gid = _gid(app)
    _add(app, gid, "Laptop",
         warranty_expires=_midnight(TODAY + timedelta(days=10)))
    _add(app, gid, "Yogurt", expires_on=_midnight(TODAY))

    with app.app_context():
        app.config["PUBLIC_URL"] = "https://ha.example/x"
        digest = alert_digest(gid, now=NOW)
        app.config["PUBLIC_URL"] = ""

    lines = digest["text"].splitlines()
    warranty_at = next(i for i, line in enumerate(lines) if line.startswith("Warranty expiring"))
    expiring_at = next(i for i, line in enumerate(lines) if line.startswith("Expiring soon"))
    assert expiring_at == warranty_at + 1, "the expiring line belongs right after the warranty's"
    assert "http" not in lines[expiring_at], "no tap-through link, mirroring the warranty line"


# ---- restock_state flags ------------------------------------------------------

def _state(app, gid, name, min_quantity, expires_on, now=NOW):
    with app.app_context():
        item = Item(name=name, group_id=gid, quantity=1,
                    min_quantity=min_quantity, expires_on=expires_on)
        db.session.add(item)
        db.session.commit()
        return restock_state(item, now=now)


def test_restock_state_flags_an_in_window_expiry(auth_client, app):
    gid = _gid(app)
    day = TODAY + timedelta(days=5)

    state = _state(app, gid, "Filters", 4, _midnight(day))

    assert state["expiresOn"] == day.isoformat()
    assert state["isExpiringSoon"] is True


def test_restock_state_past_and_beyond_window_expiries_are_not_expiring_soon(auth_client, app):
    gid = _gid(app)

    past = _state(app, gid, "Past", 4, _midnight(TODAY - timedelta(days=1)))
    beyond = _state(app, gid, "Beyond", 4,
                    _midnight(TODAY + timedelta(days=EXPIRING_SOON_DAYS + 1)))

    # The date still rides along; only the flag says "not soon".
    assert past["isExpiringSoon"] is False and past["expiresOn"] is not None
    assert beyond["isExpiringSoon"] is False


def test_restock_state_without_an_expiry_has_no_flag(auth_client, app):
    gid = _gid(app)

    state = _state(app, gid, "Tape", 4, None)

    assert state["expiresOn"] is None and state["isExpiringSoon"] is False


def test_an_item_without_a_policy_still_has_no_restock_state(auth_client, app):
    gid = _gid(app)

    assert _state(app, gid, "Couch", None, _midnight(TODAY)) is None


def test_restock_rows_carry_the_expiry_keys_through_the_api(auth_client):
    """The digest is not the only consumer: GET /restock rows say which stock
    is expiring, keyed off the same window. Expiry relative to the real now
    because the endpoint's request has no injectable clock."""
    from app.timeutil import utcnow
    soon = (utcnow() + timedelta(days=5)).date()
    _item(auth_client, "AA batteries", quantity=1, minQuantity=4,
          expiresOn=soon.isoformat())
    _item(auth_client, "Tape", quantity=1, minQuantity=4)  # no expiry

    rows = {r["name"]: r for r in auth_client.get("/api/v1/restock").get_json()["items"]}

    assert rows["AA batteries"]["expiresOn"] == soon.isoformat()
    assert rows["AA batteries"]["isExpiringSoon"] is True
    assert rows["Tape"]["expiresOn"] is None
    assert rows["Tape"]["isExpiringSoon"] is False