"""The digest's "Expiring soon" section and the restock rows' expiry flags.

Pinned rules (mirroring the warranty block, section for section):
* everything up to today + EXPIRING_SOON_DAYS (inclusive) is listed, and an
  expiry that has already passed STAYS (flagged expired) until someone acts —
  for food or medicine "it went off" is the urgent half; an item with nothing
  left (quantity 0) is never listed;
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
from app.schemas.serializers import num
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

def test_expiry_window_is_inclusive_and_expired_items_stay_listed(auth_client, app):
    gid = _gid(app)
    today_id = _add(app, gid, "Yogurt", expires_on=_midnight(TODAY))
    last_day = TODAY + timedelta(days=EXPIRING_SOON_DAYS)
    last_id = _add(app, gid, "Milk", expires_on=_midnight(last_day))
    _add(app, gid, "Cream", expires_on=_midnight(last_day + timedelta(days=1)))
    past = TODAY - timedelta(days=1)
    past_id = _add(app, gid, "Juice", expires_on=_midnight(past))

    with app.app_context():
        digest = alert_digest(gid, now=NOW)

    assert digest["counts"]["expiringSoon"] == 3
    rows = digest["expiringSoon"]
    # Sorted by expiry: the expired one leads, flagged so.
    assert [(r["id"], r["name"], r["expires"], r["expired"]) for r in rows] == [
        (past_id, "Juice", past.isoformat(), True),
        (today_id, "Yogurt", TODAY.isoformat(), False),
        (last_id, "Milk", last_day.isoformat(), False),
    ]
    assert (f"Expired, or expires within {EXPIRING_SOON_DAYS} days (3): "
            f"Juice — expired {past.isoformat()}, Yogurt — {TODAY.isoformat()}, "
            f"Milk — {last_day.isoformat()}") in digest["text"]
    assert "Cream" not in digest["text"]


def test_an_item_with_nothing_left_is_not_listed(auth_client, app):
    """Quantity 0: the carton is used up, so it cannot go off — no nag."""
    gid = _gid(app)
    _add(app, gid, "Empty milk", quantity=0, expires_on=_midnight(TODAY))

    with app.app_context():
        digest = alert_digest(gid, now=NOW)

    assert digest["counts"]["expiringSoon"] == 0
    assert "Empty milk" not in digest["text"]


def test_every_expiring_row_carries_its_on_hand_quantity(auth_client, app):
    """Additive like `reason`: each row carries the item's on-hand number —
    the one a one-tap "used it up" posts (a restock row posts its
    suggestedQuantity the same way — the button carries one number). Whole
    counts go out as int, fractions as float, never a string. Selection,
    counts and the digest text are untouched."""
    gid = _gid(app)
    _add(app, gid, "Yogurt", quantity=2, expires_on=_midnight(TODAY))
    _add(app, gid, "Cream", quantity=2.5, expires_on=_midnight(TODAY))

    with app.app_context():
        digest = alert_digest(gid, now=NOW)

    rows = {r["name"]: r for r in digest["expiringSoon"]}
    assert rows["Yogurt"]["quantity"] == 2
    assert rows["Cream"]["quantity"] == 2.5
    assert digest["counts"]["expiringSoon"] == 2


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
            for n, off in enumerate([-3, 0, 1, EXPIRING_SOON_DAYS])]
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
            assert item.expires_on.date() <= TODAY + timedelta(days=EXPIRING_SOON_DAYS)
            assert row["expired"] == (item.expires_on.date() < TODAY)
            assert row["expires"] == item.expires_on.date().isoformat()
            # The row carries the item's own on-hand number — never a second
            # truth: what a tap on the row would post is what the item counts.
            assert row["quantity"] == num(item.quantity or 0)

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
    warranty_at = next(i for i, line in enumerate(lines) if line.startswith("Warranty expires"))
    expiring_at = next(i for i, line in enumerate(lines) if line.startswith("Expired, or expires"))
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


def test_restock_state_flags_a_past_expiry_but_not_one_beyond_the_window(auth_client, app):
    gid = _gid(app)

    past = _state(app, gid, "Past", 4, _midnight(TODAY - timedelta(days=1)))
    beyond = _state(app, gid, "Beyond", 4,
                    _midnight(TODAY + timedelta(days=EXPIRING_SOON_DAYS + 1)))

    # Expired is flagged like the digest lists it; beyond the window is not.
    assert past["isExpiringSoon"] is True and past["expiresOn"] is not None
    assert beyond["isExpiringSoon"] is False and beyond["expiresOn"] is not None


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

# ---- the in-app surfaces: HA summary + the filtered items list ---------------

def _hide(app, item_id):
    with app.app_context():
        db.session.get(Item, item_id).hidden = True
        db.session.commit()


def test_ha_summary_never_counts_a_hidden_expiring_item(auth_client, app):
    """The summary's names land in HA's recorder, which outlives any unlock:
    a hidden item is neither named nor counted, locked or unlocked."""
    from app.timeutil import utcnow
    soon = (utcnow() + timedelta(days=2)).date().isoformat()
    secret = _item(auth_client, "Secret Salve", expiresOn=soon)
    _hide(app, secret["id"])
    _item(auth_client, "Milk", expiresOn=soon)
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})

    for unlocked in (False, True):
        if unlocked:
            auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
        rows = auth_client.get("/api/v1/ha/summary").get_json()["expiringSoon"]
        assert rows["count"] == 1, f"unlocked={unlocked}"
        assert [r["name"] for r in rows["items"]] == ["Milk"]


def test_items_list_expiring_filter_is_soonest_first_and_vault_locked_returns_nothing_hidden(auth_client, app):
    from app.timeutil import utcnow
    today = utcnow().date()
    late = _item(auth_client, "Ham", expiresOn=(today + timedelta(days=9)).isoformat())
    early = _item(auth_client, "Old yogurt", expiresOn=(today - timedelta(days=2)).isoformat())
    _item(auth_client, "Rice", expiresOn=(today + timedelta(days=EXPIRING_SOON_DAYS + 5)).isoformat())
    _item(auth_client, "Couch")
    secret = _item(auth_client, "Secret Salve", expiresOn=today.isoformat())
    _hide(app, secret["id"])
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})

    body = auth_client.get("/api/v1/items?expiring=true").get_json()

    assert [i["id"] for i in body["items"]] == [early["id"], late["id"]]
    assert body["total"] == 2, "a locked vault's item must not even be counted"
    # Unfiltered list is untouched by the new parameter's absence.
    names = {i["name"] for i in auth_client.get("/api/v1/items").get_json()["items"]}
    assert {"Rice", "Couch", "Ham"} <= names


def test_items_list_expiring_filter_is_tenant_scoped(auth_client, app, client):
    from app.timeutil import utcnow
    soon = (utcnow().date() + timedelta(days=1))
    client.post("/api/v1/users/register",
                json={"email": "b@b.com", "password": "password", "name": "B"})
    with app.app_context():
        gid_b = db.session.query(User).filter_by(email="b@b.com").first().group_id
    _add(app, gid_b, "Theirs", expires_on=_midnight(soon))
    _item(auth_client, "Mine", expiresOn=soon.isoformat())

    names = [i["name"] for i in auth_client.get("/api/v1/items?expiring=true").get_json()["items"]]

    assert names == ["Mine"]


# ---- one rule: the SQL set and the row flags agree -----------------------------

def test_the_expiring_query_and_the_expiry_rule_agree_at_every_edge(auth_client, app):
    """expiring_clause is the SQL form of report_dates.expiry_state: an item is
    in the digest's set exactly when the rule flags it — at the past, today and
    window edges, and for a legacy stored time of day."""
    from app.services.alerts import expiring_items
    from app.services.report_dates import expiry_state
    gid = _gid(app)
    days = {
        "Yesterday": _midnight(TODAY - timedelta(days=1)),
        "Today": _midnight(TODAY),
        "Last day": _midnight(TODAY + timedelta(days=EXPIRING_SOON_DAYS)),
        "Last day, late": _midnight(TODAY + timedelta(days=EXPIRING_SOON_DAYS))
        + timedelta(hours=23, minutes=59),
        "Day after": _midnight(TODAY + timedelta(days=EXPIRING_SOON_DAYS + 1)),
    }
    for name, value in days.items():
        _add(app, gid, name, expires_on=value)

    with app.app_context():
        listed = {i.name for i in expiring_items(gid, TODAY)}
    flagged = {n for n, v in days.items()
               if expiry_state(v, EXPIRING_SOON_DAYS, TODAY) is not None}

    assert listed == flagged == {"Yesterday", "Today", "Last day", "Last day, late"}


def test_the_digests_restock_rows_flag_expiry_against_the_digests_own_day(auth_client, app):
    """alert_digest(now=...) hands its instant to restock_suggestions, and the
    rows' isExpiringSoon is computed against that same day — not the real
    clock — so a low row is flagged exactly when the digest lists its expiry."""
    gid = _gid(app)
    # Beyond the window on NOW's day, long expired by the real clock (the
    # suite runs after 2026-03-01): the old wall-clock check flagged it.
    _add(app, gid, "AA batteries", quantity=1, min_quantity=4,
         expires_on=_midnight(TODAY + timedelta(days=EXPIRING_SOON_DAYS + 10)))
    _add(app, gid, "Milk", quantity=1, min_quantity=4,
         expires_on=_midnight(TODAY + timedelta(days=2)))

    with app.app_context():
        digest = alert_digest(gid, now=NOW)
        from app.services.restock import restock_suggestions
        low = {r["name"]: r for r in restock_suggestions(gid, include_hidden=False, now=NOW)}

    assert low["AA batteries"]["isExpiringSoon"] is False
    assert low["Milk"]["isExpiringSoon"] is True
    assert {r["name"] for r in digest["expiringSoon"]} == {"Milk"}


def test_an_empty_restock_row_carries_no_expiry_flag(auth_client, app):
    """Only stock that is there can go off: the digest leaves an item with
    nothing left out of its expiring set, so its restock row (on hand 0, the
    most urgent buy) must not wear an "expired" badge for stock it no longer
    has. The date still travels, for the record."""
    gid = _gid(app)
    with app.app_context():
        item = Item(name="Milk", group_id=gid, quantity=0, min_quantity=2,
                    expires_on=_midnight(TODAY - timedelta(days=3)))
        db.session.add(item)
        db.session.commit()
        state = restock_state(item, now=NOW)
        digest = alert_digest(gid, now=NOW)

    assert state["isExpiringSoon"] is False
    assert state["expiresOn"] == (TODAY - timedelta(days=3)).isoformat()
    assert digest["counts"]["expiringSoon"] == 0


def test_items_list_expiring_filter_honours_a_picked_sort(auth_client):
    """The list's sort dropdown sends what it shows: orderBy=expiresOn is
    soonest first, orderBy=name really sorts by name on the expiring set, and
    a list sorted by expiry outside the filter puts undated items last."""
    from app.timeutil import utcnow
    today = utcnow().date()
    _item(auth_client, "Apples", expiresOn=(today + timedelta(days=9)).isoformat())
    _item(auth_client, "Zucchini", expiresOn=(today + timedelta(days=4)).isoformat())
    _item(auth_client, "Couch")

    def names(query):
        return [i["name"] for i in auth_client.get(f"/api/v1/items?{query}").get_json()["items"]]

    assert names("expiring=true&orderBy=expiresOn") == ["Zucchini", "Apples"]
    assert names("expiring=true") == ["Zucchini", "Apples"]  # the default, unchanged
    assert names("expiring=true&orderBy=name") == ["Apples", "Zucchini"]
    assert names("orderBy=expiresOn") == ["Zucchini", "Apples", "Couch"]
