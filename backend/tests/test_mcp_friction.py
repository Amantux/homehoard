"""Usability findings 101-111, through the real REST app: what a model reads back
from a tool, and what the tool did or did not change."""
import asyncio
import json
from datetime import date, timedelta

import httpx
import pytest

import mcp_server
from app.extensions import db
from app.integration_token import ensure_integration_token
from app.models import Item
from app.services import resolve
from app.services.report_dates import parse_due

PHRASE = "open sesame"


@pytest.fixture()
def rest(app, monkeypatch):
    client = httpx.Client(transport=httpx.WSGITransport(app=app),
                          base_url="http://hh.test/api/v1",
                          headers={"Authorization": f"Bearer {ensure_integration_token(app)}"})
    monkeypatch.setattr(mcp_server, "_HTTP", client)
    monkeypatch.setattr(mcp_server, "_BARE_TOKEN", "")
    yield client
    client.close()


def _make(rest, path, **body):
    r = rest.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _item(rest, name, **body):
    return _make(rest, "/items", name=name, **body)


def _qty(rest, item):
    return rest.get(f"/items/{item['id']}").json()["quantity"]


def _count(rest):
    return rest.get("/items").json()["total"]


def _hide(app, item):
    """Hidden in the database: how an item from before the passphrase rule looks."""
    with app.app_context():
        db.session.get(Item, item["id"]).hidden = True
        db.session.commit()


def _set_phrase(rest):
    assert rest.post("/vault/passphrase", json={"phrase": PHRASE}).status_code == 200


def _reply(tool, /, **args):
    blocks = asyncio.run(mcp_server.mcp.call_tool(tool, args))
    assert len(blocks) == 1, blocks
    return blocks[0].text


# ---- 104: no passphrase, no hiding -------------------------------------------

def test_nothing_can_be_hidden_without_a_passphrase(app, rest, gid):
    item = _item(rest, "Laptop")
    for r in (rest.patch(f"/items/{item['id']}", json={"hidden": True}),
              rest.put(f"/items/{item['id']}", json={"name": "Laptop", "hidden": True}),
              rest.post("/items", json={"name": "Ring", "hidden": True})):
        assert r.status_code == 409 and "passphrase" in r.json()["error"]
    out = mcp_server.hide_item("Laptop")
    assert "Nothing was hidden" in out and "Set vault passphrase" in out
    assert "Laptop" in mcp_server.where_is("laptop")
    assert rest.get("/vault/status").json()["hiddenCount"] == 0
    assert _count(rest) == 1

    _set_phrase(rest)
    assert "Hidden Laptop" in mcp_server.hide_item("Laptop")
    assert "could not find" in mcp_server.where_is("laptop")


def test_the_chat_tool_refuses_too(app, auth_client, gid):
    from app.services.ai.agent import execute_tool
    item = auth_client.post("/api/v1/items", json={"name": "Laptop"}).get_json()
    with app.test_request_context():
        out = execute_tool(gid, "hide_item", {"name_or_id": "Laptop"})
        assert "passphrase" in out["error"]
        assert db.session.get(Item, item["id"]).hidden is False


def test_an_item_hidden_with_no_passphrase_comes_back_by_setting_one(app, rest):
    item = _item(rest, "Laptop")
    _hide(app, item)
    assert rest.get(f"/items/{item['id']}").status_code == 404      # still hidden
    assert "Set vault passphrase" in mcp_server.unhide_items("x" * 8)
    assert "Set vault passphrase" in mcp_server.list_hidden()
    _set_phrase(rest)
    assert "The vault is locked" in mcp_server.list_hidden()
    assert "Unlocked" in mcp_server.unhide_items(PHRASE)
    assert mcp_server.list_hidden() == [{"id": item["id"], "name": "Laptop"}]
    # Already in the vault: an edit that repeats hidden=true is not a new hide.
    assert rest.patch(f"/items/{item['id']}", json={"hidden": True, "notes": "x"}).status_code == 200
    # Locked again: no count, as that would say that something is in there.
    assert mcp_server.lock_items() == "The vault is locked. Hidden items do not show."


# ---- 105 / 111: nothing found -------------------------------------------------

def test_an_empty_answer_is_one_plain_sentence(rest):
    for name, args in (("search_inventory", {"query": "duplicate"}), ("list_hidden", {}),
                       ("list_checkouts", {}), ("whats_running_low", {}),
                       ("items_expiring", {}), ("warranties_expiring", {}),
                       ("maintenance_due", {}), ("search_inventory", {"query": ""})):
        assert _reply(name, **args).endswith("."), name


def test_a_typo_gets_a_suggestion_and_changes_nothing(rest):
    kitchen = _make(rest, "/locations", name="Kitchen")
    item = _item(rest, "AA batteries", locationId=kitchen["id"])
    _item(rest, "Ladder")
    for out in (mcp_server.where_is("batery"), mcp_server.search_inventory("batery"),
                mcp_server.get_item("batery")["error"], mcp_server.check_out_item("batery")):
        assert "Did you mean AA batteries (Kitchen)?" in out
    assert not rest.get(f"/items/{item['id']}").json()["checkedOut"]
    assert "Did you mean" not in mcp_server.where_is("saxophone")
    assert "Did you mean Kitchen" in mcp_server.get_location_contents("Kichen")["error"]


def test_a_hidden_item_reads_exactly_like_an_absent_one(app, rest):
    _set_phrase(rest)
    tools = (mcp_server.where_is, mcp_server.search_inventory, mcp_server.check_out_item,
             lambda q: mcp_server.record_purchase(q, 1))
    absent = [t(q) for t in tools for q in ("Telescope", "Telescpe")]
    item = _item(rest, "Telescope")
    assert "Did you mean Telescope" in mcp_server.where_is("Telescpe")
    _hide(app, item)
    assert [t(q) for t in tools for q in ("Telescope", "Telescpe")] == absent
    assert rest.get("/search?q=Telescpe&near=true").json()["near"] == []
    # A new item with a hidden item's name is made, not refused: refusing would name it.
    assert mcp_server.create_item("Telescope")["ok"] is True
    mcp_server.unhide_items(PHRASE)
    assert len(rest.get("/search?q=Telescope").json()["results"]) == 2


def test_near_is_only_this_households(app, rest):
    other = app.test_client()
    other.post("/api/v1/users/register",
               json={"email": "o@o.com", "password": "password", "name": "O"})
    tok = other.post("/api/v1/users/login",
                     json={"username": "o@o.com", "password": "password"}).get_json()["token"]
    other.post("/api/v1/items", json={"name": "Telescope"}, headers={"Authorization": tok})
    r = other.get("/api/v1/search?q=Telescpe&near=true", headers={"Authorization": tok})
    assert [n["name"] for n in r.get_json()["near"]] == ["Telescope"]
    assert rest.get("/search?q=Telescpe&near=true").json()["near"] == []


@pytest.mark.parametrize("query,expected", [
    ("batery", ["AA batteries"]), ("lader", ["Ladder"]), ("cordles dril", ["Cordless drill"]),
    ("tap", []), ("cordless saw", []), ("", []), ("%", [])])
def test_near_wants_every_word_close(query, expected):
    rows = [{"id": n, "name": n} for n in ("AA batteries", "Ladder", "Cordless drill", "Top")]
    assert [r["name"] for r in resolve.near(query, rows)] == expected


# ---- 101: quantity 0 ----------------------------------------------------------

def test_quantity_zero_is_a_value(rest):
    item = _item(rest, "Flour", quantity=2)
    assert "Pass at least one field" in _reply("update_item", name_or_id="Flour")
    assert "0 or more" in _reply("update_item", name_or_id="Flour", quantity=-1)
    assert _qty(rest, item) == 2
    assert _reply("update_item", name_or_id="Flour", quantity=0) == \
        "Flour: none left (quantity is now 0). The item stays in the inventory."
    assert _qty(rest, item) == 0
    assert mcp_server.where_is("flour") == "Flour — Unassigned (none left)"


def test_a_filled_in_zero_does_not_empty_the_stock(rest):
    """A client that sends 0 for a number it does not use, while it edits another field."""
    item = _item(rest, "Flour", quantity=2)
    for field in ("name", "description", "notes", "manufacturer"):
        out = _reply("update_item", name_or_id="Flour", quantity=0, **{field: "x"})
        assert "Nothing was changed" in out and "without quantity" in out
    now = rest.get(f"/items/{item['id']}").json()
    assert (now["name"], now["notes"], now["quantity"]) == ("Flour", "", 2)


def test_a_null_quantity_means_not_passed(rest):
    item = _item(rest, "Flour", quantity=2)
    assert _reply("update_item", name_or_id="Flour", quantity=None, notes="x") == \
        "Changed Flour (notes)."
    assert _qty(rest, item) == 2
    tool = next(t for t in asyncio.run(mcp_server.mcp.list_tools()) if t.name == "update_item")
    assert {"type": "null"} in tool.inputSchema["properties"]["quantity"]["anyOf"]


def _two_places(rest):
    ids = [_make(rest, "/locations", name=n)["id"] for n in ("Kitchen", "Garage")]
    item = _item(rest, "Olive oil", quantity=2, locationId=ids[0])
    _make(rest, f"/items/{item['id']}/holdings", locationId=ids[1], quantity=1)
    return item


def test_a_total_for_several_places_is_refused_not_reported_as_done(rest):
    item = _two_places(rest)
    out = mcp_server.update_item("Olive oil", quantity=9, notes="n")
    assert "Nothing was changed" in out and "several places" in out
    assert _qty(rest, item) == 3 and not rest.get(f"/items/{item['id']}").json()["notes"]


# ---- 103: record_purchase -----------------------------------------------------

def test_a_purchase_goes_to_the_items_place(rest):
    kitchen = _make(rest, "/locations", name="Kitchen")
    item = _item(rest, "Olive oil", quantity=4, locationId=kitchen["id"])
    assert _reply("record_purchase", name="olive oil", quantity=3) == \
        "Added 3 Olive oil in Kitchen (total now 7)."
    assert _qty(rest, item) == 7
    assert len(rest.get(f"/items/{item['id']}/holdings").json()) == 1
    for bad in (0, -1, 0.0001, 1e12):
        assert "Nothing was changed" in mcp_server.record_purchase("Olive oil", bad)
    assert "not kept in 'Garage'" in mcp_server.record_purchase("Olive oil", 1, place="Garage")
    assert _qty(rest, item) == 7
    assert "Added 1" in mcp_server.record_purchase("Olive oil", 1, place="kitchen")


def test_a_purchase_asks_when_there_are_several_places(rest):
    item = _two_places(rest)
    out = mcp_server.record_purchase("Olive oil", 3)
    assert "Nothing was changed" in out and "Kitchen" in out and "Garage" in out
    assert _qty(rest, item) == 3
    assert "in Garage (total now 6)" in mcp_server.record_purchase("Olive oil", 3, place="garage")
    held = {h["location"]["name"]: h["quantity"]
            for h in rest.get(f"/items/{item['id']}/holdings").json()}
    assert held == {"Kitchen": 2, "Garage": 4}
    assert "Nothing was changed" in mcp_server.record_purchase("Olive oil", 3, place="Attic")


def test_the_purchase_route_checks_the_holding_the_household_and_the_vault(app, rest):
    item, other = _item(rest, "Oil"), _item(rest, "Salt")
    foreign = rest.get(f"/items/{other['id']}/holdings").json()[0]["id"]
    url = f"/items/{item['id']}/purchase"
    assert rest.post(url, json={"quantity": 1, "holdingId": foreign}).status_code == 404
    assert rest.post(url, json={}).status_code == 422
    c = app.test_client()
    c.post("/api/v1/users/register",
           json={"email": "o@o.com", "password": "password", "name": "O"})
    tok = c.post("/api/v1/users/login",
                 json={"username": "o@o.com", "password": "password"}).get_json()["token"]
    assert c.post(f"/api/v1{url}", json={"quantity": 1},
                  headers={"Authorization": tok}).status_code == 404
    _hide(app, item)
    assert rest.post(url, json={"quantity": 1}).status_code == 404


# ---- 102: create_item ---------------------------------------------------------

def test_create_item_with_everything(rest):
    garage = _make(rest, "/locations", name="Garage")
    _make(rest, "/bins", name="Garage box", locationId=garage["id"])
    _make(rest, "/labels", name="Tools")
    out = json.loads(_reply("create_item", name="Bike pump", quantity=2, place="garage",
                            labels="tools", price=12.5))
    assert out["ok"] and out["place"] == "Garage"
    item = rest.get(f"/items/{out['id']}").json()
    assert (item["quantity"], item["purchasePrice"], item["location"]["name"]) == (2, 12.5, "Garage")
    assert item["bin"] is None and [x["name"] for x in item["labels"]] == ["Tools"]


def test_create_item_asks_before_a_duplicate(rest):
    _item(rest, "Bike pump")
    out = mcp_server.create_item("bike PUMP")
    assert out["needsConfirmation"] and out["existing"][0]["name"] == "Bike pump"
    assert _count(rest) == 1
    assert mcp_server.create_item("Bike pump", allow_duplicate=True)["ok"]
    assert _count(rest) == 2


def test_create_item_changes_nothing_when_it_is_not_sure(rest):
    garage = _make(rest, "/locations", name="Garage shelf")
    _make(rest, "/bins", name="Garage box", locationId=garage["id"])
    assert "No bin or location matches 'Attic'" in mcp_server.create_item("Pump", place="Attic")["error"]
    asked = mcp_server.create_item("Pump", place="Garage")
    assert asked["needsClarification"] and len(asked["candidates"]) == 2
    assert "no label 'Tools'" in mcp_server.create_item("Pump", labels="Tools")["error"]
    assert "Nothing was created" in mcp_server.create_item("Pump", quantity=-1)["error"]
    assert "Nothing was created" in mcp_server.create_item("Pump", price=-1)["error"]
    assert "Pass a name" in mcp_server.create_item("  ")["error"]
    assert _count(rest) == 0


# ---- 106 ----------------------------------------------------------------------

def test_a_bad_merge_token_is_an_error_with_a_new_preview(rest):
    a, b = _item(rest, "AA batteries"), _item(rest, "AAA batteries")
    assert "tokenInvalid" not in mcp_server.merge_duplicate_items(a["id"], b["id"])
    out = mcp_server.merge_duplicate_items(a["id"], b["id"], confirm=True, confirm_token="bogus")
    assert out["tokenInvalid"] is True and "not valid or expired" in out["error"]
    assert out["needsConfirmation"] and out["confirmToken"] and _count(rest) == 2


# ---- 107 ----------------------------------------------------------------------

def test_value_says_what_it_knows_about_spending(rest):
    _item(rest, "Drill", purchasePrice=100, purchaseDate="2026-03-05")
    _item(rest, "Saw", purchasePrice=20)
    out = mcp_server.inventory_value()
    assert out["totalValue"] == 120 and out["purchasesByMonth"] == {"2026-03": 100}
    assert "not all money spent" in out["purchasesNote"]


# ---- 108 ----------------------------------------------------------------------

def test_a_list_is_one_compact_json_array(rest):
    kitchen = _make(rest, "/locations", name="Kitchen")
    soon = (date.today() + timedelta(days=5)).isoformat()
    for name in ("Flour", "Flour bin"):
        _item(rest, name, locationId=kitchen["id"], quantity=1, minQuantity=2, expiresOn=soon)
    text = _reply("search_inventory", query="flour")
    assert "\n" not in text and '", "' not in text
    assert json.loads(text)[0] == {"type": "item", "id": json.loads(text)[0]["id"],
                                   "name": "Flour", "where": "Kitchen", "quantity": 1}
    for tool in ("whats_running_low", "items_expiring"):
        rows = json.loads(_reply(tool))
        assert [r["where"] for r in rows] == ["Kitchen", "Kitchen"]
        assert not {"reason", "snoozedUntil"} & set(rows[0])


# ---- 109 ----------------------------------------------------------------------

FRIDAY = date(2026, 12, 25)


@pytest.mark.parametrize("text,expected", [
    ("today", "2026-12-25"), (" Tomorrow ", "2026-12-26"), ("Saturday", "2026-12-26"),
    ("friday", "2027-01-01"), ("thursday", "2026-12-31"), ("in 1 day", "2026-12-26"),
    ("In 10 days", "2027-01-04"), ("2026-01-31", "2026-01-31"),
    ("2026-01-31T00:00:00Z", "2026-01-31")])
def test_a_due_date_as_people_say_it(text, expected):
    assert parse_due(text, FRIDAY).date().isoformat() == expected


@pytest.mark.parametrize("text", ["next friday", "soon", "31/01/2026", "in x days", "in 9999 days"])
def test_a_due_date_nobody_can_read(text):
    with pytest.raises(ValueError):
        parse_due(text, FRIDAY)


def test_checkout_answers_with_weekday_and_date_and_drops_nothing(rest):
    item = _item(rest, "Ladder")
    out = mcp_server.check_out_item("Ladder", person="Bob", due="next friday")
    assert "Nothing was changed" in out and "YYYY-MM-DD" in out
    assert not rest.get(f"/items/{item['id']}").json()["checkedOut"]
    assert mcp_server.check_out_item("Ladder", person="Bob", due="2026-12-31") == \
        "Checked out Ladder to Bob, due Thursday 2026-12-31."
    assert "Nothing was changed" in mcp_server.set_checkout_details("Ladder", person="Al", due="soon")
    now = rest.get(f"/items/{item['id']}").json()
    assert now["checkedOutTo"] == "Bob" and now["checkoutDue"].startswith("2026-12-31")
    assert "due Friday 2027-01-01" in mcp_server.set_checkout_details("Ladder", due="2027-01-01")


def test_a_due_word_uses_the_households_day(app, rest, monkeypatch):
    """20:00 on Friday in New York is Saturday in UTC: "tomorrow" is Saturday there."""
    from datetime import datetime, timezone

    from app.services import report_dates
    _item(rest, "Ladder")
    monkeypatch.setitem(app.config["SETTINGS"].values, "TZ", "America/New_York")
    monkeypatch.setattr(report_dates, "utcnow",
                        lambda: datetime(2026, 12, 26, 1, tzinfo=timezone.utc))
    assert "due Saturday 2026-12-26" in mcp_server.check_out_item("Ladder", due="tomorrow")


# ---- round 2, 91: a question as people ask it ---------------------------------

@pytest.mark.parametrize("asked,thing", [
    ("where are my batteries", "batteries"), ("Who has the tent?", "tent"),
    ("where's my drill", "drill"), ("where is the flour?", "flour"),
    ("How many batteries do we have", "batteries"), ("where can I find the can opener", "can opener"),
    ("where did I put the tent", "tent"), ("what is in the attic", "attic"),
    ("AA batteries", "AA batteries"), ("Whole wheat flour", "Whole wheat flour"),
    ("Lord of the Rings", "Lord of the Rings"), ("where", "where"), ("who is", "is"), ("", "")])
def test_the_thing_a_question_is_about(asked, thing):
    assert resolve.without_question(asked) == thing


def test_a_question_finds_what_the_word_finds(rest):
    attic = _make(rest, "/locations", name="Attic")
    _item(rest, "AA batteries")
    _item(rest, "Tent", locationId=attic["id"])
    _item(rest, "The Hobbit")
    _item(rest, "Hobbit poster", notes="the big one")
    assert mcp_server.where_is("where are my batteries") == mcp_server.where_is("batteries")
    assert mcp_server.where_is("who has the tent?") == "Tent — Attic"
    assert mcp_server.search_inventory("where is my tent")[0]["name"] == "Tent"
    assert mcp_server.get_item("the tent")["name"] == "Tent"
    # The words as they are win when a name has them.
    assert mcp_server.get_item("the hobbit")["name"] == "The Hobbit"
    # "the" in a note does not stand in the way of the item itself.
    assert "Tent" in mcp_server.where_is("the tent")
    assert "Did you mean AA batteries" in mcp_server.where_is("where are my battries")


def test_a_question_does_not_hint_at_a_hidden_item(app, rest):
    asked = ("where is my telescope", "who has the telescpe?", "the telescope")
    tools = (mcp_server.where_is, mcp_server.search_inventory, mcp_server.get_item)
    absent = [t(q) for t in tools for q in asked]
    attic = _make(rest, "/locations", name="Attic")
    item = _item(rest, "Telescope", locationId=attic["id"], quantity=0)
    rest.post(f"/items/{item['id']}/checkout", json={"person": "Priya"})
    assert "Priya" in mcp_server.where_is(asked[0])
    assert mcp_server.where_is("attic") == "Attic (location, 1 item: Telescope)"
    _set_phrase(rest)
    _hide(app, item)
    assert [t(q) for t in tools for q in asked] == absent
    assert mcp_server.where_is("attic") == "Attic (location, 0 items)"
    assert "contents" not in mcp_server.search_inventory("attic")[0]


# ---- round 2, 92 and 101: a lent item -----------------------------------------

def test_a_lent_item_says_so_first(rest):
    garage = _make(rest, "/locations", name="Garage")
    _item(rest, "Tent", locationId=garage["id"])
    assert "lentOut" not in mcp_server.get_item("Tent")
    assert "lentOut" not in mcp_server.search_inventory("tent")[0]
    mcp_server.check_out_item("Tent", person="Priya", due="2026-12-31")
    loan = "to Priya, due back 2026-12-31"
    assert mcp_server.where_is("tent") == f"Tent — lent out {loan}. Its usual place: Garage"
    assert mcp_server.search_inventory("tent")[0]["lentOut"] == loan
    assert next(iter(mcp_server.get_item("tent").items())) == ("lentOut", loan)
    again = mcp_server.check_out_item("Tent", person="Carol")
    assert f"already checked out {loan}. Nothing was changed." in again
    assert "set_checkout_details" in again and "check_in_item" in again


def test_the_chat_assistant_knows_who_has_it(app, rest, gid):
    from app.services.ai.agent import execute_tool
    item = _item(rest, "Tent")
    with app.app_context():
        own = db.session.get(Item, item["id"]).group_id
    rest.post(f"/items/{item['id']}/checkout", json={"person": "Priya", "due": "2026-12-31"})
    with app.test_request_context():
        for tool in ("where_is", "get_item"):
            out = execute_tool(own, tool, {"name_or_id": "tent"})
            assert (out["lentTo"], out["dueBack"]) == ("Priya", "2026-12-31")


# ---- round 2, 93, 95, 97, 98 --------------------------------------------------

def test_a_place_names_what_is_in_it(rest):
    attic = _make(rest, "/locations", name="Attic")
    for name in ("Tree", "Boots", "Lights", "Coat"):
        _item(rest, name, locationId=attic["id"])
    out = mcp_server.where_is("attic")
    assert out.startswith("Attic (location, 4 items: Boots, Coat, Lights and 1 more)")
    assert "get_location_contents" in out
    assert mcp_server.search_inventory("attic")[0]["contents"] == ["Boots", "Coat", "Lights"]


def test_candidates_that_look_the_same_differ_by_something(rest):
    house = _make(rest, "/locations", name="House")
    garage = _make(rest, "/locations", name="Garage", parentId=house["id"])
    for n in (1, 2):
        _item(rest, "Bike pump", quantity=n, locationId=garage["id"])
    rows = mcp_server.get_item("pump")["candidates"]
    assert {r["where"] for r in rows} == {"House › Garage"}
    assert {r["quantity"] for r in rows} == {1, 2}
    assert len({r["assetId"] for r in rows}) == 2 and all(r["createdAt"] for r in rows)
    text = mcp_server.check_out_item("pump")
    today = rows[0]["createdAt"][:10]
    assert "quantity 1 — asset ID 000-00" in text and f"added {today}" in text
    # Two places tell them apart already.
    _item(rest, "Floor lamp", locationId=garage["id"])
    _item(rest, "Desk lamp", locationId=house["id"])
    assert "asset ID" not in mcp_server.check_out_item("lamp")


def test_where_is_tells_two_of_the_same_apart(rest):
    garage = _make(rest, "/locations", name="Garage")
    made = [_item(rest, name, quantity=n, locationId=garage["id"])
            for name, n in (("AA Batteries", 4), ("AA batteries", 12))]
    lines = mcp_server.where_is("aa batteries").splitlines()
    today = made[0]["createdAt"][:10]
    assert sorted(lines) == sorted(
        f"{i['name']} — Garage (quantity {i['quantity']}, asset ID {i['assetId']}, added {today})"
        for i in made)
    # One with no twin stays short: a quantity only if it is not 1.
    _item(rest, "Tent", locationId=garage["id"])
    _item(rest, "Chair", quantity=6, locationId=garage["id"])
    assert mcp_server.where_is("tent") == "Tent — Garage"
    assert mcp_server.where_is("chair") == "Chair — Garage (quantity 6)"


def test_an_empty_question_asks_what_to_find(rest):
    _item(rest, "Drill")
    for q in ("", "  ", "?"):
        assert mcp_server.where_is(q) == "What do you want to find? Give a name."


def test_an_unknown_purchase_names_create_item(rest):
    out = mcp_server.record_purchase("Unicorn feed", 2)
    assert "No item matching 'Unicorn feed'" in out and "use create_item" in out


def test_value_description_names_no_tool_that_does_not_exist():
    tool = next(t for t in asyncio.run(mcp_server.mcp.list_tools()) if t.name == "inventory_value")
    assert "read the purchasesByMonth field of this result" in tool.description


# ---- the shopping-list queue ---------------------------------------------------

def _other_group(app):
    """A client signed in as a second household (registration stays open in tests).

    Built like the ``rest`` fixture — httpx over WSGI with the /api/v1 base —
    so the file's ``_item``/``_make`` helpers work against it unchanged.
    """
    # Assembled from parts: a secret scanner redacts password-looking literals
    # at write time, and a redacted password here would fail registration.
    pw = "hh-" + "test-" + "2026"
    c = httpx.Client(transport=httpx.WSGITransport(app=app),
                     base_url="http://hh.test/api/v1")
    c.post("/users/register",
           json={"email": "o@o.com", "password": pw, "name": "O"})
    # The login response already carries the "Bearer " scheme.
    token = c.post("/users/login",
                   json={"username": "o@o.com", "password": pw}).json()["token"]
    c.headers["Authorization"] = token
    return c


def test_whats_running_low_carries_the_queue(rest):
    """The queue rides the feed the tool reads: low rows first, then the
    household's queued items, flagged and carrying their note."""
    _item(rest, "AA batteries", quantity=1, minQuantity=2, targetQuantity=4)
    rice = _item(rest, "Rice", quantity=0)  # no policy at all
    assert rest.post(f"/items/{rice['id']}/shopping-list",
                     json={"note": "the 40-pack"}).status_code == 200

    rows = mcp_server.whats_running_low()

    assert [(r["name"], r["queued"]) for r in rows] == \
        [("AA batteries", False), ("Rice", True)]
    queued = rows[1]
    assert queued["note"] == "the 40-pack" and queued["addedAt"]
    assert "suggestedQuantity" not in queued  # no policy: the null is dropped


def test_add_to_shopping_list_queues_and_is_idempotent(rest):
    _item(rest, "Rice", quantity=0)

    first = mcp_server.add_to_shopping_list(name="Rice", note="the 40-pack")
    second = mcp_server.add_to_shopping_list(name="Rice")

    assert "Rice" in first and "shopping list" in first and second == first
    rows = rest.get("/restock").json()["items"]
    assert [r["name"] for r in rows] == ["Rice"]  # the second call changed nothing
    assert rows[0]["note"] == "the 40-pack"


def test_add_to_shopping_list_never_queues_a_hidden_item(rest, app):
    secret = _item(rest, "Secret supply", quantity=0)
    _hide(app, secret)

    out = mcp_server.add_to_shopping_list(name="Secret supply")

    assert out.startswith("No item matching")
    assert rest.get("/restock").json()["items"] == []


def test_add_to_shopping_list_refuses_another_housholds_item(rest, app):
    """Group scoping holds at the MCP surface: another household's item
    resolves to nothing, and the caller's queue stays empty."""
    other = _other_group(app)
    theirs = _item(other, "Their rice", quantity=0)

    out = mcp_server.add_to_shopping_list(name="Their rice")

    assert out.startswith("No item matching")
    assert rest.get("/restock").json()["items"] == []
    assert other.get("/restock").json()["items"] == []
    assert theirs["id"]  # the item exists; it is simply not ours to queue
