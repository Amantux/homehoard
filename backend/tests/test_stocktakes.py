"""Stocktake sessions end to end: the lifecycle, the one-open-session rule,
the vault-aware expected set, barcode resolution, apply semantics, terminal
sessions, group scoping, and the HB.* CSV export.

The invariants live in services/stocktakes.py; these drive the public API the
way the SPA does. Helper/fixture style follows test_holdings.py and
test_barcode.py (auth_client + gid; cross-group tests build their own clients
and flip ALLOW_REGISTRATION, per test_barcode_resolve_is_group_scoped).
"""
import csv
import io

from app.extensions import db
from app.models import Item, QrTag
from app.services import stocktakes


def _loc(c, name):
    return c.post("/api/v1/locations", json={"name": name}).get_json()


def _bin(c, name, loc_id=None):
    body = {"name": name}
    if loc_id:
        body["locationId"] = loc_id
    return c.post("/api/v1/bins", json=body).get_json()


def _item(c, **kw):
    return c.post("/api/v1/items", json=kw).get_json()


def _start(c, **scope):
    return c.post("/api/v1/stocktakes", json=scope)


def _record(c, sid, code, outcome="found", **kw):
    return c.post(f"/api/v1/stocktakes/{sid}/entries",
                  json={"code": code, "outcome": outcome, **kw})


def _qty(c, item_id):
    return c.get(f"/api/v1/items/{item_id}").get_json()["quantity"]


def _hide(app, item_id):
    with app.app_context():
        db.session.get(Item, item_id).hidden = True
        db.session.commit()


# ---- lifecycle -------------------------------------------------------------

def test_location_scope_lifecycle(auth_client):
    loc = _loc(auth_client, "Garage")
    attic = _loc(auth_client, "Attic")
    a = _item(auth_client, name="A", quantity=3, locationId=loc["id"],
              barcode="111")
    b = _item(auth_client, name="B", quantity=2, locationId=loc["id"],
              barcode="222")
    # A bin under the location: its holdings inherit the bin's location, so a
    # LOCATION stocktake counts what sits in its bins too.
    drawer = _bin(auth_client, "Drawer", loc["id"])
    c = _item(auth_client, name="C", quantity=1, binId=drawer["id"],
              barcode="333")
    outside = _item(auth_client, name="Out", quantity=9,
                    locationId=attic["id"], barcode="999")

    r = _start(auth_client, locationId=loc["id"])
    assert r.status_code == 201
    p = r.get_json()
    sid = p["id"]
    assert p["status"] == "open"
    assert p["scope"] == {"kind": "location", "id": loc["id"], "name": "Garage"}
    assert p["counts"] == {"expected": 3, "found": 0, "missing": 0,
                           "notScanned": 3}
    # Out lives in another location: never in the expected set.
    assert {i["name"] for i in p["items"]} == {"A", "B", "C"}
    assert p["finishedAt"] is None

    # record: A found at a different count, B missing, C never scanned
    r = _record(auth_client, sid, "111", countedQuantity=5)
    assert r.status_code == 200
    p = r.get_json()
    assert p["counts"]["found"] == 1
    assert p["discrepancies"] == [{"id": a["id"], "name": "A", "recorded": 3,
                                   "counted": 5, "delta": 2}]
    p = _record(auth_client, sid, "222", outcome="missing").get_json()
    assert p["counts"] == {"expected": 3, "found": 1, "missing": 1,
                           "notScanned": 1}

    # GET progress is the same payload (a refreshed UI resumes from here)
    assert auth_client.get(f"/api/v1/stocktakes/{sid}").get_json() == p

    # the list shows the open session, newest first
    listing = auth_client.get("/api/v1/stocktakes").get_json()
    assert [s["id"] for s in listing["sessions"]] == [sid]
    assert listing["total"] == 1

    # apply: the counted quantity is written; missing/unscanned/out-of-scope
    # are not.
    r = auth_client.post(f"/api/v1/stocktakes/{sid}/apply")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "applied"
    assert body["finishedAt"] is not None
    assert _qty(auth_client, a["id"]) == 5
    assert _qty(auth_client, b["id"]) == 2
    assert _qty(auth_client, c["id"]) == 1
    assert _qty(auth_client, outside["id"]) == 9


def test_bin_scope_counts_only_that_bin(auth_client):
    loc = _loc(auth_client, "Garage")
    drawer = _bin(auth_client, "Drawer", loc["id"])
    toolbox = _bin(auth_client, "Toolbox", loc["id"])
    _item(auth_client, name="A", quantity=3, binId=drawer["id"], barcode="111")
    _item(auth_client, name="B", quantity=1, binId=toolbox["id"], barcode="222")

    p = _start(auth_client, binId=drawer["id"]).get_json()
    assert p["scope"] == {"kind": "bin", "id": drawer["id"], "name": "Drawer"}
    assert [i["name"] for i in p["items"]] == ["A"]
    # recorded is the IN-SCOPE holding quantity, not the item total
    assert p["items"][0]["recorded"] == 3


# ---- one open session per group ---------------------------------------------

def test_a_second_open_session_is_rejected(auth_client):
    loc = _loc(auth_client, "Garage")
    assert _start(auth_client, locationId=loc["id"]).status_code == 201
    r = _start(auth_client, locationId=loc["id"])
    assert r.status_code == 409
    assert "already open" in r.get_json()["error"]


def test_a_new_session_may_start_after_apply_or_cancel(auth_client):
    loc = _loc(auth_client, "Garage")
    first = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    assert auth_client.post(f"/api/v1/stocktakes/{first}/apply").status_code == 200
    second = _start(auth_client, locationId=loc["id"])
    assert second.status_code == 201
    second_id = second.get_json()["id"]
    assert auth_client.post(f"/api/v1/stocktakes/{second_id}/cancel").status_code == 200
    # terminal sessions free the rule again — in either direction
    assert _start(auth_client, locationId=loc["id"]).status_code == 201


# ---- the expected set --------------------------------------------------------

def test_expected_set_is_the_groups_placed_items(auth_client):
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="Placed", quantity=1, locationId=loc["id"])
    _item(auth_client, name="Unplaced", quantity=1)   # no placement: never in scope
    arch = _item(auth_client, name="Archived", quantity=1, locationId=loc["id"])
    auth_client.patch(f"/api/v1/items/{arch['id']}", json={"archived": True})

    p = _start(auth_client, locationId=loc["id"]).get_json()
    assert [i["name"] for i in p["items"]] == ["Placed"]


def test_hidden_items_are_absent_while_the_vault_is_locked(auth_client, app):
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="Seen", quantity=1, locationId=loc["id"],
          barcode="111")
    secret = _item(auth_client, name="Secret", quantity=1,
                   locationId=loc["id"], barcode="222")
    # A tag printed while the item was visible: tag resolution is NOT the
    # vault boundary — the expected-set gate is (record_entry's docstring).
    tag = auth_client.post("/api/v1/qr-tags", json={
        "kind": "item", "targetId": secret["id"], "source": "external",
        "code": "SECRET-TAG"}).get_json()
    _hide(app, secret["id"])

    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    p = auth_client.get(f"/api/v1/stocktakes/{sid}").get_json()
    assert [i["name"] for i in p["items"]] == ["Seen"]
    assert p["counts"]["expected"] == 1

    # the hidden item's product barcode resolves to NOTHING while locked
    # (vault-aware lookup), so it can never enter the found list.
    r = _record(auth_client, sid, "222", countedQuantity=1)
    assert r.status_code == 400
    assert r.get_json() == {"error": "invalid barcode"}

    # ...and even its registered tag cannot smuggle it in: the tag resolves to
    # the item, but the item is outside the expected set while locked.
    r = _record(auth_client, sid, tag["token"], countedQuantity=1)
    assert r.status_code == 400
    assert r.get_json() == {"error": "invalid barcode"}
    p = auth_client.get(f"/api/v1/stocktakes/{sid}").get_json()
    assert "Secret" not in {i["name"] for i in p["items"]}

    # unlock: the expected set is LIVE, so the same session now sees the item
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    p = auth_client.get(f"/api/v1/stocktakes/{sid}").get_json()
    assert {i["name"] for i in p["items"]} == {"Seen", "Secret"}
    # and the tag-recorded count lands now
    assert _record(auth_client, sid, tag["token"],
                   countedQuantity=4).status_code == 200
    auth_client.post(f"/api/v1/stocktakes/{sid}/apply")
    assert _qty(auth_client, secret["id"]) == 4


# ---- barcode resolution -------------------------------------------------------

def test_entry_resolves_a_product_barcode(auth_client):
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="Drill", quantity=1, locationId=loc["id"],
          barcode="012345678905")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    r = _record(auth_client, sid, "012345678905", countedQuantity=2)
    assert r.status_code == 200
    assert r.get_json()["counts"]["found"] == 1


def test_entry_resolves_a_registered_tag_via_the_scan_url_flow(auth_client):
    """The qrtags scan_url flow: the QR encodes <base>/#/t/<token>; the token
    (what the SPA scans and passes on) resolves the entry."""
    loc = _loc(auth_client, "Garage")
    item = _item(auth_client, name="Drill", quantity=1, locationId=loc["id"])
    tag = auth_client.post("/api/v1/qr-tags", json={
        "kind": "item", "targetId": item["id"], "source": "external",
        "code": "MY-QR-PAYLOAD"}).get_json()
    assert tag["scanUrl"].endswith(f"/#/t/{tag['token']}")

    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    r = _record(auth_client, sid, tag["token"], outcome="found")
    assert r.status_code == 200
    assert r.get_json()["counts"]["found"] == 1


def test_generated_token_with_an_underscore_still_scans(app, auth_client, gid):
    """token_urlsafe draws from the URL-safe base64 alphabet, so about one
    token in six contains "_" — which items.py's barcode grammar excludes. A
    printed tag must scan regardless, so the entry gate admits the token shape
    and not only the barcode shape (pinned deterministically here rather than
    waiting for gen_token to roll an underscore)."""
    loc = _loc(auth_client, "Garage")
    item = _item(auth_client, name="Drill", quantity=1, locationId=loc["id"])
    with app.app_context():
        # What qrtags.create_tag stores for a generated tag: code == token.
        value = "abc" + "_" + "def-123"  # a token_urlsafe shape with an "_"
        tag = QrTag(kind="item", item_id=item["id"], group_id=gid,
                    token=value, code=value)
        db.session.add(tag)
        db.session.commit()
        token = tag.token
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    r = _record(auth_client, sid, token)
    assert r.status_code == 200
    assert r.get_json()["counts"]["found"] == 1


def test_malformed_codes_are_rejected_like_items_py(auth_client):
    """_BARCODE_RE is the gate items.py applies to scanned codes; a stocktake
    entry rejects malformed codes with the same error."""
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="A", quantity=1, locationId=loc["id"])
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    for code in ("has space", "under_score", "é", "x" * 65, ""):
        r = _record(auth_client, sid, code, countedQuantity=1)
        assert r.status_code == 400, code
        assert r.get_json() == {"error": "invalid barcode"}, code


def test_out_of_scope_and_unknown_codes_get_the_same_error(auth_client):
    loc = _loc(auth_client, "Garage")
    attic = _loc(auth_client, "Attic")
    _item(auth_client, name="Here", quantity=1, locationId=loc["id"],
          barcode="111")
    _item(auth_client, name="There", quantity=1, locationId=attic["id"],
          barcode="222")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]

    # a well-formed code naming an item outside the session's scope ...
    r = _record(auth_client, sid, "222", countedQuantity=1)
    assert r.status_code == 400
    assert r.get_json() == {"error": "invalid barcode"}
    # ... and a code naming nothing are the same fact to the counter
    r = _record(auth_client, sid, "999", countedQuantity=1)
    assert r.status_code == 400
    assert r.get_json() == {"error": "invalid barcode"}


def test_bin_scope_rejects_an_item_in_another_bin(auth_client):
    loc = _loc(auth_client, "Garage")
    drawer = _bin(auth_client, "Drawer", loc["id"])
    toolbox = _bin(auth_client, "Toolbox", loc["id"])
    _item(auth_client, name="A", quantity=1, binId=toolbox["id"], barcode="111")
    sid = _start(auth_client, binId=drawer["id"]).get_json()["id"]
    assert _record(auth_client, sid, "111").status_code == 400


def test_invalid_outcome_is_rejected(auth_client):
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="A", quantity=1, locationId=loc["id"],
          barcode="111")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    r = _record(auth_client, sid, "111", outcome="maybe")
    assert r.status_code == 422


# ---- apply semantics ----------------------------------------------------------

def test_apply_writes_a_single_placement_count(auth_client):
    loc = _loc(auth_client, "Garage")
    item = _item(auth_client, name="A", quantity=3, locationId=loc["id"],
                 barcode="111")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    _record(auth_client, sid, "111", countedQuantity=7)
    auth_client.post(f"/api/v1/stocktakes/{sid}/apply")
    full = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert full["quantity"] == 7
    assert full["holdings"][0]["quantity"] == 7


def test_apply_rejects_bad_counts_at_record_time(auth_client):
    """_validate_quantity discipline (per test_invalid_input.py): negative,
    NaN, Infinity, more than 3 decimal places, over the Numeric(12, 3) range —
    refused at record time, never stored."""
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="A", quantity=3, locationId=loc["id"],
          barcode="111")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    for bad in (-1, -0.5, "nan", "inf", "-inf", "1.2345", 1e12):
        r = _record(auth_client, sid, "111", countedQuantity=bad)
        assert r.status_code == 422, bad
    p = auth_client.get(f"/api/v1/stocktakes/{sid}").get_json()
    assert p["counts"]["found"] == 0   # nothing was recorded


def test_a_null_count_never_zeroes_the_item(auth_client):
    """Mirrors test_put_quantity_null_does_not_zero_the_item: a JS form
    serialiser sends null for an untouched field; apply must write NOTHING,
    not zero."""
    loc = _loc(auth_client, "Garage")
    omitted = _item(auth_client, name="Omitted", quantity=5,
                    locationId=loc["id"], barcode="111")
    explicit = _item(auth_client, name="Explicit", quantity=4,
                     locationId=loc["id"], barcode="222")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    # found, count key omitted entirely
    assert _record(auth_client, sid, "111").status_code == 200
    # found, count explicitly null (what a JS form serialiser sends)
    r = auth_client.post(f"/api/v1/stocktakes/{sid}/entries",
                         json={"code": "222", "outcome": "found",
                               "countedQuantity": None})
    assert r.status_code == 200
    auth_client.post(f"/api/v1/stocktakes/{sid}/apply")
    assert _qty(auth_client, omitted["id"]) == 5
    assert _qty(auth_client, explicit["id"]) == 4


def test_a_missing_entry_never_writes_even_with_a_stray_count(auth_client):
    loc = _loc(auth_client, "Garage")
    item = _item(auth_client, name="A", quantity=4, locationId=loc["id"],
                 barcode="111")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    r = _record(auth_client, sid, "111", outcome="missing", countedQuantity=0)
    assert r.status_code == 200
    entry = [i for i in r.get_json()["items"] if i["name"] == "A"][0]
    assert entry["outcome"] == "missing" and entry["countedQuantity"] is None
    auth_client.post(f"/api/v1/stocktakes/{sid}/apply")
    assert _qty(auth_client, item["id"]) == 4


def test_a_multi_location_item_stays_consistent_after_apply(auth_client):
    """The item-form write path ignores a form quantity for multi-placement
    items — holdings own it — so apply must leave every placement intact."""
    loc = _loc(auth_client, "Garage")
    drawer = _bin(auth_client, "Drawer", loc["id"])
    shed = _bin(auth_client, "Shed", loc["id"])
    item = _item(auth_client, name="AA", quantity=8, binId=drawer["id"],
                 barcode="111")
    auth_client.post(f"/api/v1/items/{item['id']}/holdings",
                     json={"binId": shed["id"], "quantity": 3})
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]

    # the session counts the item's summed in-scope holdings (8 + 3)
    p = auth_client.get(f"/api/v1/stocktakes/{sid}").get_json()
    entry = [i for i in p["items"] if i["name"] == "AA"][0]
    assert entry["recorded"] == 11

    _record(auth_client, sid, "111", countedQuantity=99)
    auth_client.post(f"/api/v1/stocktakes/{sid}/apply")

    full = auth_client.get(f"/api/v1/items/{item['id']}").get_json()
    assert full["quantity"] == 11, \
        "apply wrote a form quantity onto a multi-placement item"
    by_bin = {h["bin"]["name"]: h["quantity"] for h in full["holdings"]}
    assert by_bin == {"Drawer": 8, "Shed": 3}


# ---- terminal sessions ---------------------------------------------------------

def test_cancel_writes_nothing_and_closes_the_session(auth_client):
    loc = _loc(auth_client, "Garage")
    item = _item(auth_client, name="A", quantity=5, locationId=loc["id"],
                 barcode="111")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    _record(auth_client, sid, "111", countedQuantity=99)

    r = auth_client.post(f"/api/v1/stocktakes/{sid}/cancel")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "cancelled" and body["finishedAt"] is not None
    assert _qty(auth_client, item["id"]) == 5

    # terminal: no entries, no apply, no cancel — but still readable
    assert _record(auth_client, sid, "111").status_code == 409
    assert auth_client.post(f"/api/v1/stocktakes/{sid}/apply").status_code == 409
    assert auth_client.post(f"/api/v1/stocktakes/{sid}/cancel").status_code == 409
    assert auth_client.get(f"/api/v1/stocktakes/{sid}").status_code == 200


def test_an_applied_session_is_terminal(auth_client):
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="A", quantity=5, locationId=loc["id"],
          barcode="111")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    auth_client.post(f"/api/v1/stocktakes/{sid}/apply")
    assert _record(auth_client, sid, "111").status_code == 409
    assert auth_client.post(f"/api/v1/stocktakes/{sid}/apply").status_code == 409
    assert auth_client.post(f"/api/v1/stocktakes/{sid}/cancel").status_code == 409
    assert auth_client.get(f"/api/v1/stocktakes/{sid}").status_code == 200


# ---- scope validation -----------------------------------------------------------

def test_scope_is_exactly_one_of_location_or_bin(auth_client):
    loc = _loc(auth_client, "Garage")
    drawer = _bin(auth_client, "Drawer", loc["id"])
    assert _start(auth_client).status_code == 422                       # neither
    assert _start(auth_client, locationId=loc["id"],
                 binId=drawer["id"]).status_code == 422                  # both


# ---- group scoping -----------------------------------------------------------------

def test_sessions_are_group_scoped(app):
    """Another group cannot see or mutate the session — a foreign id is a 404,
    indistinguishable from an absent one (cf. test_barcode_resolve_is_group_scoped)."""
    app.config["ALLOW_REGISTRATION"] = True
    a, b = app.test_client(), app.test_client()

    def _reg(c, email):
        c.post("/api/v1/users/register",
               json={"email": email, "password": "password", "name": email})
        tok = c.post("/api/v1/users/login",
                     json={"username": email, "password": "password"}
                     ).get_json()["token"]
        c.environ_base["HTTP_AUTHORIZATION"] = tok

    _reg(a, "a@a.com")
    _reg(b, "b@b.com")
    loc = a.post("/api/v1/locations", json={"name": "Garage"}).get_json()
    a.post("/api/v1/items", json={"name": "A", "quantity": 2,
                                  "locationId": loc["id"], "barcode": "111"})
    sid = a.post("/api/v1/stocktakes",
                 json={"locationId": loc["id"]}).get_json()["id"]

    # B cannot see, record against, apply, cancel or export A's session...
    assert b.get(f"/api/v1/stocktakes/{sid}").status_code == 404
    assert b.post(f"/api/v1/stocktakes/{sid}/entries",
                  json={"code": "111", "outcome": "found"}).status_code == 404
    assert b.post(f"/api/v1/stocktakes/{sid}/apply").status_code == 404
    assert b.post(f"/api/v1/stocktakes/{sid}/cancel").status_code == 404
    assert b.get(f"/api/v1/stocktakes/{sid}/export.csv").status_code == 404
    # ...and B's own list stays empty
    assert b.get("/api/v1/stocktakes").get_json()["sessions"] == []
    # B cannot even start a session scoped to A's location
    assert b.post("/api/v1/stocktakes",
                  json={"locationId": loc["id"]}).status_code == 404

    # A's session is untouched and still the group's only open one
    p = a.get(f"/api/v1/stocktakes/{sid}").get_json()
    assert p["status"] == "open" and p["counts"]["expected"] == 1
    assert a.post("/api/v1/stocktakes",
                  json={"locationId": loc["id"]}).status_code == 409


# ---- HB.* CSV export ---------------------------------------------------------------

def test_export_csv_of_an_applied_stocktake(auth_client):
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="A", quantity=3, locationId=loc["id"],
          barcode="111")
    _item(auth_client, name="B", quantity=2, locationId=loc["id"],
          barcode="222")
    _item(auth_client, name="C", quantity=1, locationId=loc["id"],
          barcode="333")
    _item(auth_client, name="D", quantity=1, locationId=loc["id"],
          barcode="444")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    _record(auth_client, sid, "111", countedQuantity=5)     # A: recount
    _record(auth_client, sid, "222", outcome="missing")     # B: missing
    # C: never scanned. D: found with a fractional count.
    _record(auth_client, sid, "444", countedQuantity=2.5)
    auth_client.post(f"/api/v1/stocktakes/{sid}/apply")

    r = auth_client.get(f"/api/v1/stocktakes/{sid}/export.csv")
    assert r.status_code == 200
    assert r.mimetype == "text/csv"
    assert "attachment" in r.headers.get("Content-Disposition", "")
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    # the HB.* header discipline (csv_io): uppercase HB-prefixed columns
    assert rows[0] == ["HB.item_name", "HB.outcome", "HB.recorded_quantity",
                       "HB.counted_quantity", "HB.delta"]
    assert rows[0] == stocktakes.EXPORT_HEADERS
    # One row per expected item, in expected (name) order. After the apply the
    # written count IS the recorded quantity — the sheet reports the state the
    # apply left behind. Fractional values go out as num() formats them.
    assert rows[1] == ["A", "found", "5", "5", "0"]
    assert rows[2] == ["B", "missing", "2", "", ""]
    assert rows[3] == ["C", "not_scanned", "1", "", ""]
    assert rows[4] == ["D", "found", "2.5", "2.5", "0"]


def test_export_is_refused_unless_applied(auth_client):
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="A", quantity=1, locationId=loc["id"])
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    assert auth_client.get(f"/api/v1/stocktakes/{sid}/export.csv").status_code == 409
    auth_client.post(f"/api/v1/stocktakes/{sid}/cancel")
    assert auth_client.get(f"/api/v1/stocktakes/{sid}/export.csv").status_code == 409


def test_export_neutralizes_formula_injection(auth_client):
    """_csv_safe discipline (csv_io / reports): a cell starting with = + - @ is
    prefixed with a quote so a spreadsheet treats it as text."""
    loc = _loc(auth_client, "Garage")
    _item(auth_client, name="=EVIL", quantity=1, locationId=loc["id"],
          barcode="111")
    sid = _start(auth_client, locationId=loc["id"]).get_json()["id"]
    auth_client.post(f"/api/v1/stocktakes/{sid}/apply")
    r = auth_client.get(f"/api/v1/stocktakes/{sid}/export.csv")
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    assert rows[1][0] == "'=EVIL"