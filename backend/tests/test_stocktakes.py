"""Stocktake: count one location or bin by placement, review, apply in one step."""
import threading
import time

import pytest

from app.extensions import db
from app.models import Item, ItemHolding, Stocktake, StocktakeLine
from app.services import stocktakes

H = "/api/v1"


@pytest.fixture()
def api(auth_client):
    return Api(auth_client)


class Api:
    def __init__(self, c):
        self.c = c

    def post(self, path, expect=(200, 201), **body):
        r = self.c.post(H + path, json=body)
        assert r.status_code in (expect if isinstance(expect, tuple) else (expect,)), (
            path, r.status_code, r.get_data(as_text=True))
        return r.get_json()

    def get(self, path):
        r = self.c.get(H + path)
        assert r.status_code == 200, (path, r.status_code)
        return r.get_json()

    def place(self, kind="locations", name="Garage", **kw):
        return self.post(f"/{kind}", name=name, **kw)["id"]

    def item(self, name, quantity=1, **kw):
        return self.post("/items", name=name, quantity=quantity, **kw)["id"]

    def quantity(self, item_id):
        return self.get(f"/items/{item_id}")["quantity"]

    def start(self, **place):
        return Count(self, self.post("/stocktakes", **place)["id"])


class Count:
    def __init__(self, api, id_):
        self.api, self.id, self.url = api, id_, f"/stocktakes/{id_}"

    def view(self):
        return self.api.get(self.url)

    def rows(self):
        return {(r["name"], r["bin"]): r for r in self.view()["rows"]}

    def row(self, name, bin_=None):
        return self.rows()[name, bin_]

    def count(self, name, outcome, bin_=None, expect=200, **kw):
        row = self.row(name, bin_)
        return self.api.post(f"{self.url}/lines", expect=expect, outcome=outcome,
                             **{"holdingId": row["holdingId"], "recorded": row["recorded"]} | kw)

    def apply(self, expect=200):
        return self.api.post(f"{self.url}/apply", expect=expect,
                             revision=self.view()["revision"])


def _hide(app, item_id, hidden=True):
    with app.app_context():
        db.session.get(Item, item_id).hidden = hidden
        db.session.commit()


def _phrase(api):
    api.c.post(f"{H}/vault/passphrase", json={"phrase": "open sesame"})


def _unlock(api):
    api.post("/vault/unlock", phrase="open sesame")


def _lock(api):
    api.c.post(f"{H}/vault/lock", json={})


# ---- the whole flow ---------------------------------------------------------

def test_count_review_apply(api):
    loc = api.place()
    ids = {n: api.item(n, q, locationId=loc)
           for n, q in (("Drill", 1), ("Screws", 10), ("Tape", 4), ("Rope", 2))}
    count = api.start(locationId=loc)
    assert (count.view()["counted"], count.view()["total"]) == (0, 4)

    count.count("Drill", "found")
    count.count("Screws", "quantity", quantity=7.5)
    count.count("Tape", "missing")

    v = count.view()
    assert (v["counted"], v["total"], v["conflicts"]) == (3, 4, [])
    assert [(c["name"], c["from"], c["to"]) for c in v["changes"]] == [
        ("Screws", 10, 7.5), ("Tape", 4, 0)]
    assert api.quantity(ids["Screws"]) == 10, "nothing is written before the apply"

    done = count.apply()
    assert done["status"] == "applied" and done["counted"] == 3
    assert [(c["name"], c["from"], c["to"]) for c in done["changes"]] == [
        ("Screws", 10, 7.5), ("Tape", 4, 0)]
    # Rope was never counted, and that is not the same as missing.
    assert {n: api.quantity(i) for n, i in ids.items()} == {
        "Drill": 1, "Screws": 7.5, "Tape": 0, "Rope": 2}
    # Missing keeps the item and its place.
    tape = api.get(f"/items/{ids['Tape']}")
    assert tape["location"]["id"] == loc and tape["placementCount"] == 1


def test_counting_again_replaces_the_line_and_a_line_can_be_taken_back(api):
    loc = api.place()
    api.item("Tape", 4, locationId=loc)
    count = api.start(locationId=loc)
    first = count.count("Tape", "missing")
    second = count.count("Tape", "quantity", quantity="3")
    assert first["id"] == second["id"] and second == {
        "id": first["id"], "counted": 3, "recorded": 4}
    assert api.c.delete(f"{H}{count.url}/lines/{second['id']}").status_code == 204
    assert count.row("Tape")["line"] is None and count.view()["changes"] == []


def test_starting_again_resumes_and_each_place_has_its_own_count(api):
    loc = api.place()
    b = api.place("bins", "Box", locationId=loc)
    r = api.c.post(f"{H}/stocktakes", json={"locationId": loc})
    again = api.c.post(f"{H}/stocktakes", json={"locationId": loc})
    assert (r.status_code, again.status_code) == (201, 200)
    assert r.get_json()["id"] == again.get_json()["id"]
    assert api.start(binId=b).id != r.get_json()["id"]
    assert len(api.get("/stocktakes")["open"]) == 2


def test_the_database_refuses_a_second_open_count(app, api):
    """The service looks first; this is what stops two phones starting at once."""
    from sqlalchemy.exc import IntegrityError
    loc = api.place()
    api.start(locationId=loc)
    with app.app_context():
        first = db.session.query(Stocktake).one()
        db.session.add(Stocktake(group_id=first.group_id, location_id=loc))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_an_applied_count_is_closed_and_the_place_can_be_counted_again(api):
    loc = api.place()
    api.item("Tape", 4, locationId=loc)
    count = api.start(locationId=loc)
    holding = count.row("Tape")["holdingId"]
    count.apply()
    for r in (api.c.post(f"{H}{count.url}/lines", json={"holdingId": holding, "recorded": 4, "outcome": "found"}),
              api.c.post(f"{H}{count.url}/apply", json={"revision": "x"}),
              api.c.delete(f"{H}{count.url}")):
        assert r.status_code == 409 and "already been applied" in r.get_json()["error"]
    assert api.start(locationId=loc).id != count.id
    listed = api.get("/stocktakes")
    assert [s["id"] for s in listed["applied"]] == [count.id] and len(listed["open"]) == 1


def test_discarding_changes_nothing(api):
    loc = api.place()
    tape = api.item("Tape", 4, locationId=loc)
    count = api.start(locationId=loc)
    count.count("Tape", "missing")
    assert api.c.delete(f"{H}{count.url}").status_code == 204
    assert api.c.get(f"{H}{count.url}").status_code == 404
    assert api.quantity(tape) == 4


# ---- placements -------------------------------------------------------------

def test_only_the_placement_in_the_counted_place_is_written(api):
    """An item kept in two places: the PR's apply went through the item form, which
    ignores a quantity then, and said it had worked."""
    here, there = api.place(name="Garage"), api.place(name="Attic")
    screws = api.item("Screws", 10, locationId=here)
    api.post(f"/items/{screws}/holdings", locationId=there, quantity=100)
    count = api.start(locationId=here)
    assert count.row("Screws")["recorded"] == 10 and count.row("Screws")["otherPlaces"] == 1
    count.count("Screws", "quantity", quantity=8)
    count.apply()
    got = {h["location"]["id"]: h["quantity"] for h in api.get(f"/items/{screws}/holdings")}
    assert got == {here: 8, there: 100} and api.quantity(screws) == 108


def test_two_placements_inside_one_count_are_two_rows(api):
    loc = api.place()
    red, blue = (api.place("bins", n, locationId=loc) for n in ("Red", "Blue"))
    screws = api.item("Screws", 10, binId=red)
    api.post(f"/items/{screws}/holdings", binId=blue, quantity=5)
    count = api.start(locationId=loc)
    assert set(count.rows()) == {("Screws", "Red"), ("Screws", "Blue")}
    count.count("Screws", "missing", "Blue")
    count.apply()
    got = {h["bin"]["name"]: h["quantity"] for h in api.get(f"/items/{screws}/holdings")}
    assert got == {"Red": 10, "Blue": 0}, "the row nobody counted is left alone"
    # A bin's count is that bin's placement alone.
    assert [r["recorded"] for r in api.start(binId=red).view()["rows"]] == [10]


def test_missing_from_the_primary_place_makes_the_other_one_primary(api):
    here, there = api.place(name="Garage"), api.place(name="Attic")
    screws = api.item("Screws", 10, locationId=here)
    api.post(f"/items/{screws}/holdings", locationId=there, quantity=3)
    count = api.start(locationId=here)
    count.count("Screws", "missing")
    count.apply()
    item = api.get(f"/items/{screws}")
    assert (item["quantity"], item["location"]["id"]) == (3, there)


def test_archived_and_sold_items_are_not_asked_for(api):
    loc = api.place()
    api.item("Kept", locationId=loc)
    api.c.patch(f"{H}/items/{api.item('Old', locationId=loc)}", json={"archived": True})
    api.c.patch(f"{H}/items/{api.item('Gone', locationId=loc)}", json={"soldDate": "2026-01-01"})
    assert [n for n, _ in api.start(locationId=loc).rows()] == ["Kept"]


def test_a_row_at_zero_needs_a_number_not_a_found(api):
    loc = api.place()
    api.item("Bags", 0, locationId=loc)
    count = api.start(locationId=loc)
    assert "Enter how many" in count.count("Bags", "found", expect=422)["error"]
    count.count("Bags", "missing")
    assert count.view()["changes"] == [], "0 on record and none here is no change"
    count.count("Bags", "quantity", quantity=2)
    assert [c["to"] for c in count.view()["changes"]] == [2]


# ---- stock that moves between counting and applying -------------------------

def _changed(api, loc, item):
    api.post(f"/restock/{item}/restocked", quantity=5)


def _lent(api, loc, item):
    api.post(f"/items/{item}/checkout", person="Bo")


def _moved(api, loc, item):
    api.c.patch(f"{H}/items/{item}", json={"locationId": api.place(name="Attic")})


def _placement_removed(api, loc, item):
    api.post(f"/items/{item}/holdings", locationId=api.place(name="Attic"), quantity=1)
    mine = next(h["id"] for h in api.get(f"/items/{item}/holdings") if h["location"]["id"] == loc)
    assert api.c.delete(f"{H}/holdings/{mine}").status_code == 200


def _archived(api, loc, item):
    api.c.patch(f"{H}/items/{item}", json={"archived": True})


@pytest.mark.parametrize("happened, reason, says", [
    (_changed, "changed", "The quantity changed from 4 to 9"), (_lent, "lent_out", "was lent out"),
    (_moved, "gone", "moved"), (_placement_removed, "gone", "removed"),
    (_archived, "gone", "archived")])
def test_stock_that_changed_since_it_was_counted_is_reported_not_overwritten(
        api, happened, reason, says):
    loc = api.place()
    tape = api.item("Tape", 4, locationId=loc, minQuantity=5)
    rope = api.item("Rope", 2, locationId=loc)
    count = api.start(locationId=loc)
    count.count("Tape", "quantity", quantity=3)
    count.count("Rope", "missing")
    reviewed = count.view()["revision"]
    happened(api, loc, tape)
    before = api.quantity(tape)

    r = api.post(f"{count.url}/apply", expect=409, revision=reviewed)

    assert [(c["name"], c["reason"]) for c in r["conflicts"]] == [("Tape", reason)]
    assert says in r["conflicts"][0]["message"] and "Nothing was applied" in r["error"]
    assert (api.quantity(tape), api.quantity(rope)) == (before, 2), "all of it or none"
    # The review says so too, and leaving the row out lets the rest through.
    v = count.view()
    assert v["conflicts"] == r["conflicts"] and [c["name"] for c in v["changes"]] == ["Rope"]
    assert api.c.delete(f"{H}{count.url}/lines/{r['conflicts'][0]['lineId']}").status_code == 204
    count.apply()
    assert (api.quantity(tape), api.quantity(rope)) == (before, 0)


def test_counting_the_changed_row_again_settles_it(api):
    loc = api.place()
    tape = api.item("Tape", 4, locationId=loc, minQuantity=5)
    count = api.start(locationId=loc)
    count.count("Tape", "quantity", quantity=3)
    _changed(api, loc, tape)
    count.count("Tape", "quantity", quantity=8)
    assert [(c["from"], c["to"]) for c in count.apply()["changes"]] == [(9, 8)]


def test_a_quantity_that_moved_before_the_tap_is_not_taken_as_known(api):
    """The page still says 4 and someone has put 5 more in: 3 was counted against 4."""
    loc = api.place()
    tape = api.item("Tape", 4, locationId=loc, minQuantity=5)
    count = api.start(locationId=loc)
    _changed(api, loc, tape)
    for body in ({"outcome": "quantity", "quantity": 3}, {"outcome": "found"}, {"outcome": "missing"}):
        assert "changed from 4 to 9" in count.count("Tape", recorded=4, expect=409, **body)["error"]
    assert count.row("Tape")["line"] is None
    r = count.count("Tape", "found", recorded=None, expect=422)
    assert r["fields"].keys() == {"recorded"}


def test_a_count_follows_its_placement_through_a_merge(api):
    loc = api.place()
    keep, dupe = api.item("Tape", 4, locationId=loc), api.item("Tape 2", 6, locationId=loc)
    count = api.start(locationId=loc)
    count.count("Tape 2", "missing")
    api.post(f"/items/{keep}/merge", sourceId=dupe)
    assert [(c["name"], c["from"], c["to"]) for c in count.apply()["changes"]] == [("Tape", 6, 0)]
    assert api.quantity(keep) == 4


def test_a_row_found_as_expected_never_conflicts_and_never_writes(api):
    """It has nothing to write, so stock that moved on since is simply kept."""
    loc = api.place()
    tape = api.item("Tape", 4, locationId=loc, minQuantity=5)
    count = api.start(locationId=loc)
    count.count("Tape", "found")
    _changed(api, loc, tape)
    assert count.view()["conflicts"] == []
    count.apply()
    assert api.quantity(tape) == 9


def test_apply_waits_for_a_stock_write_in_flight(app, api, monkeypatch):
    """The checkout holds the item's lock while the apply arrives. Without lock_item
    the apply reads the state from before it and writes over a lent-out item."""
    from app.api import checkout
    loc = api.place()
    tape = api.item("Tape", 4, locationId=loc)
    count = api.start(locationId=loc)
    count.count("Tape", "missing")
    revision, token = count.view()["revision"], api.c.environ_base["HTTP_AUTHORIZATION"]
    real, holding_lock = checkout.parse_due, threading.Event()

    def slow(*a):
        holding_lock.set()
        time.sleep(0.6)
        return real(*a)
    monkeypatch.setattr(checkout, "parse_due", slow)
    out = {}

    def lend():
        out["lend"] = app.test_client().post(f"{H}/items/{tape}/checkout", json={"person": "Bo"},
                                             headers={"Authorization": token}).status_code
    t = threading.Thread(target=lend)
    t.start()
    assert holding_lock.wait(10)
    r = api.post(f"{count.url}/apply", expect=409, revision=revision)
    t.join(10)
    assert out["lend"] == 200 and r["conflicts"][0]["reason"] == "lent_out"
    assert api.quantity(tape) == 4


def test_every_corrected_item_is_locked_before_it_is_written(api, monkeypatch):
    """On SQLite the count's own lock already holds the whole database, so only this
    can see that each item's lock (what Postgres needs) is taken too."""
    loc = api.place()
    ids = {n: api.item(n, 4, locationId=loc) for n in ("Tape", "Rope", "Drill")}
    count = api.start(locationId=loc)
    count.count("Tape", "missing")
    count.count("Rope", "quantity", quantity=9)
    count.count("Drill", "found")
    locked, real = [], stocktakes.lock_items

    def spy(item_ids):
        assert db.session.get(Item, ids["Tape"]).quantity == 4, "locked before anything is written"
        locked.append(set(item_ids))
        real(item_ids)
    monkeypatch.setattr(stocktakes, "lock_items", spy)
    count.apply()
    assert locked == [{ids["Tape"], ids["Rope"]}]


def test_what_is_applied_is_what_was_reviewed(api):
    loc = api.place()
    tape = api.item("Tape", 4, locationId=loc)
    count = api.start(locationId=loc)
    count.count("Tape", "quantity", quantity=3)
    reviewed = count.view()["revision"]
    count.count("Tape", "missing")  # another phone, after the review was read
    r = api.post(f"{count.url}/apply", expect=409, revision=reviewed)
    assert "changed after you reviewed" in r["error"] and api.quantity(tape) == 4
    assert api.post(f"{count.url}/apply", expect=422)["fields"].keys() == {"revision"}


# ---- lent out ---------------------------------------------------------------

def test_a_lent_out_item_is_not_missing(api):
    """Checking out leaves the quantity alone, so the app still says 1 here."""
    loc = api.place()
    drill = api.item("Drill", 1, locationId=loc)
    api.item("Rope", 2, locationId=loc)
    api.post(f"/items/{drill}/checkout", person="Bo")
    count = api.start(locationId=loc)
    v = count.view()
    assert v["total"] == 1, "nobody is asked to find it"
    assert (count.row("Drill")["lentOut"], count.row("Drill")["lentTo"]) == (True, "Bo")
    for outcome in ("found", "missing"):
        assert "check it in first" in count.count("Drill", outcome, expect=409)["error"]
    count.apply()
    assert api.quantity(drill) == 1
    # Back home it is counted like anything else.
    api.post(f"/items/{drill}/checkin")
    assert api.start(locationId=loc).view()["total"] == 2


# ---- the vault --------------------------------------------------------------

def _with_a_hidden_drill(app, api):
    """Counted with the vault open: the hidden drill missing, the tape at 3."""
    loc = api.place()
    drill, tape = api.item("Secret Drill", 2, locationId=loc), api.item("Tape", 4, locationId=loc)
    _phrase(api)
    _hide(app, drill)
    _unlock(api)
    count = api.start(locationId=loc)
    count.count("Secret Drill", "missing")
    count.count("Tape", "quantity", quantity=3)
    return loc, drill, tape, count


def test_a_locked_session_sees_and_counts_nothing_hidden(app, api):
    loc, drill, tape, count = _with_a_hidden_drill(app, api)
    opened = count.view()
    assert (opened["counted"], opened["total"], len(opened["changes"])) == (2, 2, 2)
    hidden = count.row("Secret Drill")
    _lock(api)

    v = count.view()
    assert (v["counted"], v["total"]) == (1, 1)
    assert [c["name"] for c in v["changes"]] == ["Tape"] and v["conflicts"] == []
    assert api.get("/stocktakes")["open"][0]["counted"] == 1
    assert v["revision"] != opened["revision"]
    # Its placement answers exactly as one that doesn't exist, and so does its line.
    absent = api.post(f"{count.url}/lines", expect=404, holdingId="nope", recorded=2, outcome="found")
    assert absent == {"error": "This item is not in this count."}
    for outcome in ("found", "missing"):
        assert api.post(f"{count.url}/lines", expect=404, holdingId=hidden["holdingId"],
                        recorded=2, outcome=outcome) == absent
    assert api.c.delete(f"{H}{count.url}/lines/{hidden['line']['id']}").status_code == 404


def test_applying_locked_leaves_hidden_items_alone_and_says_nothing(app, api):
    loc, drill, tape, count = _with_a_hidden_drill(app, api)
    _lock(api)
    done = count.apply()
    assert [c["name"] for c in done["changes"]] == ["Tape"]
    assert done["skipped"] == [] and "Secret" not in str(done)
    assert "Secret" not in str(count.view())
    _unlock(api)
    assert (api.quantity(drill), api.quantity(tape)) == (2, 3)
    # Whoever can see it is told that its count was never applied.
    assert [c["name"] for c in count.view()["skipped"]] == ["Secret Drill"]


def test_a_hidden_conflict_is_not_reported_while_locked(app, api):
    loc, drill, tape, count = _with_a_hidden_drill(app, api)
    api.post(f"/items/{drill}/checkout", person="Bo")
    assert [c["name"] for c in count.view()["conflicts"]] == ["Secret Drill"]
    _lock(api)
    assert count.view()["conflicts"] == []
    count.apply()
    assert api.quantity(tape) == 3


def test_a_vault_that_closed_since_the_review_stops_the_apply(app, api):
    """The review listed two changes. Writing one of them and calling it done would
    be a lie, so it asks for another look, naming nothing."""
    loc, drill, tape, count = _with_a_hidden_drill(app, api)
    reviewed = count.view()["revision"]
    _lock(api)
    r = api.post(f"{count.url}/apply", expect=409, revision=reviewed)
    assert "Secret" not in str(r) and "conflicts" not in r
    assert api.quantity(tape) == 4


def test_an_item_hidden_after_it_was_counted_drops_out(app, api):
    loc = api.place()
    drill = api.item("Drill", 2, locationId=loc)
    count = api.start(locationId=loc)
    count.count("Drill", "missing")
    _hide(app, drill)
    v = count.view()
    assert (v["rows"], v["total"], v["counted"], v["changes"]) == ([], 0, 0, [])
    count.apply()
    _hide(app, drill, hidden=False)
    assert api.quantity(drill) == 2


# ---- scope, credentials, input ----------------------------------------------

def _other_household(app):
    c = app.test_client()
    c.post(f"{H}/users/register", json={"email": "o@x.com", "password": "password", "name": "O"})
    c.environ_base["HTTP_AUTHORIZATION"] = c.post(
        f"{H}/users/login", json={"username": "o@x.com", "password": "password"}).get_json()["token"]
    return Api(c)


def test_another_households_ids_read_as_absent(app, api):
    loc = api.place()
    b = api.place("bins", "Box")
    api.item("Tape", 4, locationId=loc)
    count = api.start(locationId=loc)
    line = count.count("Tape", "missing")
    revision = count.view()["revision"]
    other = _other_household(app)
    assert other.get("/stocktakes") == {"open": [], "applied": []}
    for r in (other.c.post(f"{H}/stocktakes", json={"locationId": loc}),
              other.c.post(f"{H}/stocktakes", json={"binId": b}),
              other.c.get(f"{H}{count.url}"), other.c.delete(f"{H}{count.url}"),
              other.c.post(f"{H}{count.url}/apply", json={"revision": revision}),
              other.c.delete(f"{H}{count.url}/lines/{line['id']}")):
        assert r.status_code == 404
    # Nor can their own count be pointed at this household's rows.
    theirs = other.start(locationId=other.place())
    assert other.post(f"{theirs.url}/lines", expect=404, outcome="missing", recorded=4,
                      holdingId=count.row("Tape")["holdingId"])["error"] == stocktakes.NOT_IN_COUNT
    assert other.c.delete(f"{H}{theirs.url}/lines/{line['id']}").status_code == 404
    assert count.row("Tape")["line"] == line


def test_a_read_only_key_can_look_but_not_count(app, api):
    loc = api.place()
    api.item("Tape", 4, locationId=loc)
    count = api.start(locationId=loc)
    line = count.count("Tape", "missing")
    holding, revision = count.row("Tape")["holdingId"], count.view()["revision"]
    key = api.post("/tokens", name="ro", access="read")["token"]
    c = app.test_client()
    c.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {key}"
    assert c.get(f"{H}{count.url}").status_code == 200
    for r in (c.post(f"{H}/stocktakes", json={"locationId": loc}),
              c.post(f"{H}{count.url}/lines", json={"holdingId": holding, "outcome": "found"}),
              c.delete(f"{H}{count.url}/lines/{line['id']}"),
              c.post(f"{H}{count.url}/apply", json={"revision": revision}),
              c.delete(f"{H}{count.url}")):
        assert r.status_code == 403
    assert count.view()["revision"] == revision


@pytest.mark.parametrize("quantity", [-1, "NaN", "Infinity", "1e12", 1.0001, "1\x002", "two",
                                      None, True, [], {}])
def test_a_quantity_that_isnt_one_is_refused(api, quantity):
    loc = api.place()
    api.item("Tape", 4, locationId=loc)
    count = api.start(locationId=loc)
    r = count.count("Tape", "quantity", quantity=quantity, expect=422)
    assert r["fields"].keys() == {"quantity"} and count.row("Tape")["line"] is None


@pytest.mark.parametrize("body, status", [
    ({}, 422), ({"locationId": "a", "binId": "b"}, 422), ({"locationId": "nope"}, 404),
    ({"binId": "a\x00b"}, 404), ({"locationId": ["x"]}, 404), ({"binId": {"x": 1}}, 404)])
def test_starting_needs_one_real_place(api, body, status):
    assert api.c.post(f"{H}/stocktakes", json=body).status_code == status


@pytest.mark.parametrize("holding", [None, "", "a\x00b", ["x"], {"x": 1}, 5])
def test_a_junk_row_id_is_not_in_the_count(api, holding):
    count = api.start(locationId=api.place())
    r = api.post(f"{count.url}/lines", expect=404, holdingId=holding, recorded=1, outcome="found")
    assert r["error"] == stocktakes.NOT_IN_COUNT


def test_a_total_too_large_to_store_is_refused_whole(api):
    here, there = api.place(name="Garage"), api.place(name="Attic")
    screws = api.item("Screws", 1, locationId=here)
    api.post(f"/items/{screws}/holdings", locationId=there, quantity=999999999)
    count = api.start(locationId=here)
    count.count("Screws", "quantity", quantity=5)
    assert "too large for HomeHoard" in count.apply(expect=422)["error"]
    assert api.quantity(screws) == 1000000000


def test_sizes_are_bounded(app, api, monkeypatch):
    monkeypatch.setattr(stocktakes, "MAX_ROWS", 1)
    monkeypatch.setattr(stocktakes, "KEEP_APPLIED", 2)
    loc = api.place()
    api.item("Tape", locationId=loc)
    done = [(c := api.start(locationId=loc), c.count("Tape", "found"), c.apply())[0].id
            for _ in range(3)]
    assert [s["id"] for s in api.get("/stocktakes")["applied"]] == [done[2], done[1]]
    with app.app_context():
        assert db.session.query(StocktakeLine).count() == 2, "its lines went with it"
    api.item("Rope", locationId=loc)
    assert "bins one at a time" in api.post("/stocktakes", expect=422, locationId=loc)["error"]


# ---- the rest of the app ----------------------------------------------------

@pytest.mark.parametrize("finished", [False, True])
def test_a_counted_place_and_a_counted_item_can_still_be_deleted(app, api, finished):
    loc = api.place()
    sub = api.place(name="Shelf", parentId=loc)
    b = api.place("bins", "Box", locationId=sub)
    tape = api.item("Tape", 4, binId=b)
    counts = [api.start(binId=b), api.start(locationId=sub), api.start(locationId=loc)]
    counts[0].count("Tape", "found")
    counts[1].count("Tape", "found", "Box")
    if finished:
        for c in counts:
            c.apply()
    assert api.c.delete(f"{H}/items/{tape}").status_code == 204
    assert api.c.delete(f"{H}/bins/{b}").status_code == 204
    assert api.c.delete(f"{H}/locations/{loc}").status_code == 204
    with app.app_context():
        assert not db.session.query(Stocktake).count() + db.session.query(StocktakeLine).count()


def test_a_refill_found_by_counting_ends_the_snooze_and_a_shortage_is_low_stock(api):
    loc = api.place()
    tape = api.item("Tape", 1, locationId=loc, minQuantity=5)
    bags = api.item("Bags", 9, locationId=loc, minQuantity=5)
    from datetime import date, timedelta
    api.post(f"/items/{tape}/snooze", until=(date.today() + timedelta(days=30)).isoformat())
    count = api.start(locationId=loc)
    count.count("Tape", "quantity", quantity=20)
    count.count("Bags", "quantity", quantity=2)
    before = api.get("/changes")["cursor"]
    count.apply()
    assert api.get("/changes")["cursor"] > before
    assert api.get(f"/items/{tape}")["snoozedUntil"] is None
    assert [(r["id"], r["onHand"]) for r in api.get("/restock")["items"]] == [(bags, 2)]


def test_a_row_carries_the_codes_a_scan_of_it_can_read_as(api):
    loc = api.place()
    tape = api.item("Tape", 4, locationId=loc, barcode="5012345678900")
    tag = api.post("/qr-tags", kind="item", targetId=tape)
    api.post("/qr-tags", kind="item", targetId=tape, source="external", code="SHELF 7")
    assert {"5012345678900", tag["token"], "SHELF 7"} <= set(
        api.start(locationId=loc).row("Tape")["codes"])


def test_undoing_a_merge_never_lets_a_line_write_another_items_stock(app, api):
    loc = api.place()
    keep, dupe = api.item("Tape", 4, locationId=loc), api.item("Tape 2", 6, locationId=loc)
    undo = api.post(f"/items/{keep}/merge", sourceId=dupe)["undo"]
    count = api.start(locationId=loc)
    moved = next(r for r in count.view()["rows"] if r["recorded"] == 6)
    api.post(f"{count.url}/lines", holdingId=moved["holdingId"], recorded=6, outcome="missing")
    api.post("/items/undo-merge", **undo)
    assert [c["reason"] for c in count.view()["conflicts"]] == ["gone"]
    count.apply(expect=409)
    with app.app_context():
        assert sorted(h.quantity for h in db.session.query(ItemHolding)) == [4, 6]


def _queries(app, fn):
    from sqlalchemy import event
    seen = []
    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_cursor_execute", hook := lambda *a: seen.append(a[2]))
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", hook)
    return len(seen)


def test_viewing_and_applying_cost_the_same_queries_however_many_rows(app, api):
    def queries(n):
        loc = api.place(name=f"Place {n}")
        b = api.place("bins", f"Box {n}", locationId=loc)
        for i in range(n):
            api.item(f"Thing {n}-{i}", 2, binId=b)
        count = api.start(locationId=loc)
        for r in count.view()["rows"]:
            api.post(f"{count.url}/lines", holdingId=r["holdingId"], recorded=2, outcome="missing")
        return _queries(app, count.view), _queries(app, count.apply)

    view2, apply2 = queries(2)
    view4, apply4 = queries(4)
    view8, apply8 = queries(8)
    # Viewing is bulk: the same queries however many rows. Applying is bulk too —
    # plus the history each corrected placement leaves behind, one event write per
    # corrected row — so its cost grows by the same constant per row, and never
    # more. (apply4-apply2 spans two rows, apply8-apply4 spans four.)
    assert view2 == view4 == view8
    assert (apply4 - apply2) * 2 == apply8 - apply4


def test_the_list_costs_the_same_queries_however_many_counts(app, api):
    def queries(n):
        for i in range(n):
            top = api.place(name=f"House {n}-{i}")
            loc = api.place(name=f"Room {n}-{i}", parentId=top)
            api.start(locationId=loc)
            api.start(binId=api.place("bins", f"Box {n}-{i}", locationId=loc))
        return _queries(app, lambda: api.get("/stocktakes"))

    assert queries(1) == queries(6)


def test_a_location_count_names_the_sub_locations_it_leaves_out(api):
    garage = api.place()
    bench = api.place(name="workbench", parentId=garage)
    api.place(name="Shelf", parentId=garage)
    crate = api.place("bins", name="Crate", locationId=garage)
    subs = api.start(locationId=garage).view()["place"]["subLocations"]
    assert [s["name"] for s in subs] == ["Shelf", "workbench"] and subs[1]["id"] == bench
    assert api.start(locationId=bench).view()["place"]["subLocations"] == []
    assert api.start(binId=crate).view()["place"]["subLocations"] == []
