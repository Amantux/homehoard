"""Vault mode: a hidden item is invisible everywhere until this session unlocks.

The failure mode here is SILENT — a hidden item that quietly appears in one
forgotten read path looks exactly like a working app — so the central test
enumerates surfaces rather than trusting review.
"""
import io
import json
import os
import re
import sqlite3
import uuid
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import product
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from flask import g, request
from sqlalchemy import event, select
from werkzeug.datastructures import ImmutableMultiDict

from app.api.reports_registry import REPORTS
from app.services.completeness import COMPLETENESS_FIELDS
from app.extensions import db
from app.integration_token import ensure_integration_token
from app.models import (
    AiSuggestion, Attachment, ChatMessage, ChatSession, Document, Group, Item, Job, QrTag,
    Stocktake, StocktakeLine, User, VaultUnlock,
)
from app.services import history, trash, vault
from app.services.ai.base import ChatResult, ProviderError, ToolCall


def _item(c, name, **kw):
    return c.post("/api/v1/items", json={"name": name, **kw}).get_json()


def _hide(app, item_id):
    with app.app_context():
        db.session.get(Item, item_id).hidden = True
        db.session.commit()


def _figure_in(text, figure):
    """True when ``figure`` — a hidden item's price ("999") or asset id
    ("000-001") — appears in ``text`` as a figure of its own: a JSON number
    (``"price":999.0``), a sentence ("cost 999 dollars"), a quoted id. A run of
    the same digits INSIDE something else (a timestamp's microseconds
    ``…41.999123``, a uuid, a token) is not a leak of it, and a bare substring
    check matched those, which made these leak checks flaky."""
    return re.search(rf"(?<![\w.-]){re.escape(figure)}(?![\w-])", text) is not None


def test_figure_in_finds_a_figure_and_ignores_digits_inside_other_values():
    """The leak checks below are only as good as this matcher: it must still see
    the price and the asset id wherever they stand alone, so it can never turn a
    real leak into a pass."""
    for leaked in ('{"price":999.0}', '{"price": 999}', "it cost 999 dollars",
                   "$999.00", '["999"]'):
        assert _figure_in(leaked, "999"), leaked
    assert _figure_in('{"assetId":"000-001"}', "000-001")
    for benign in ('"createdAt":"2026-12-25T19:30:41.999123+00:00"',
                   '"id":"3f2a999b-0c1d-4e5f-a999-0123456789ab"', "token=Xy999z",
                   '"total":1999.5', '"id":"1000-0012-aa"'):
        assert not _figure_in(benign, "999") and not _figure_in(benign, "000-001"), benign


def _set_phrase(auth_client, phrase="open sesame"):
    return auth_client.post("/api/v1/vault/passphrase", json={"phrase": phrase})


# Every user-facing read of items. A hidden item must appear in NONE of these
# while locked; adding a surface without adding it here is the regression this
# guards against.
_SURFACES = {
    "items list":   lambda c: c.get("/api/v1/items"),
    "search":       lambda c: c.get("/api/v1/search?q=Telescope"),
    "resolve":      lambda c: c.get("/api/v1/resolve?q=Telescope"),
    "ha summary":   lambda c: c.get("/api/v1/ha/summary"),
    "report":       lambda c: c.get("/api/v1/reports/inventory"),
    "csv export":   lambda c: c.get("/api/v1/items/export"),
    "checkouts":    lambda c: c.get("/api/v1/checkouts"),
}


@pytest.mark.parametrize("surface", sorted(_SURFACES))
def test_hidden_item_is_absent_from_every_read_surface(surface, auth_client, app):
    _item(auth_client, "Ordinary Telescope")
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])

    body = _SURFACES[surface](auth_client).get_data(as_text=True)

    assert "Secret Telescope" not in body, f"{surface} leaked a hidden item"
    assert "Ordinary Telescope" in body or surface in ("checkouts", "resolve"), \
        f"{surface} lost a visible item"


def test_hidden_item_is_not_counted_in_totals(auth_client, app):
    _item(auth_client, "Ordinary Telescope")
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])

    summary = auth_client.get("/api/v1/ha/summary").get_json()

    assert summary["totals"]["items"] == 1, "a hidden item was counted"


# ---- unlock / lock ---------------------------------------------------------

def test_unlock_with_the_right_phrase_reveals_them(auth_client, app):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")

    assert "Secret Telescope" not in auth_client.get("/api/v1/items").get_data(as_text=True)
    r = auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    assert r.status_code == 200
    assert "Secret Telescope" in auth_client.get("/api/v1/items").get_data(as_text=True)


def test_wrong_phrase_changes_nothing(auth_client, app):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")

    r = auth_client.post("/api/v1/vault/unlock", json={"phrase": "guess"})

    assert r.status_code == 403  # never 401: the SPA would treat that as signed out
    assert "Secret Telescope" not in auth_client.get("/api/v1/items").get_data(as_text=True)


def test_lock_hides_them_again(auth_client, app):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    auth_client.post("/api/v1/vault/lock")

    assert "Secret Telescope" not in auth_client.get("/api/v1/items").get_data(as_text=True)


def test_unlock_is_per_credential_not_household_wide(auth_client, app):
    """Another credential must still see nothing — that is the whole promise.

    Asserted with an API TOKEN rather than a second login: this app's JWT is a
    pure function of its claims at second resolution, so two logins inside the
    same second return the BYTE-IDENTICAL token and are therefore genuinely the
    same credential (this test raced on exactly that). Across devices or
    seconds the tokens differ and the isolation is real; a machine token is the
    unambiguous case, and the one that matters most — an automation must never
    inherit a human's unlock."""
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    assert "Secret Telescope" in auth_client.get("/api/v1/items").get_data(as_text=True)

    raw = auth_client.post("/api/v1/tokens", json={"name": "bot"}).get_json()
    machine = app.test_client()
    machine.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {raw['token']}"

    body = machine.get("/api/v1/items").get_data(as_text=True)
    assert "Secret Telescope" not in body, "an API token inherited a human's unlock"


# ---- the trap: you must be able to get them back ---------------------------

def test_hidden_items_can_be_listed_and_unhidden_after_unlock(auth_client, app):
    """Unlock, then list and unhide: the way a hidden item comes back."""
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    listed = auth_client.get("/api/v1/items?onlyHidden=true").get_json()
    assert [i["name"] for i in listed["items"]] == ["Secret Telescope"]

    auth_client.patch(f"/api/v1/items/{secret['id']}", json={"hidden": False})
    auth_client.post("/api/v1/vault/lock")
    assert "Secret Telescope" in auth_client.get("/api/v1/items").get_data(as_text=True)


def test_status_gives_a_count_only_to_a_session_that_may_see_the_items(auth_client, app):
    """The owner's rule: while locked it returns nothing. A 0 tells as much as a 2, so a
    locked vault gives the same answer full and empty."""
    _set_phrase(auth_client)
    empty = auth_client.get("/api/v1/vault/status").get_json()
    _hide(app, _item(auth_client, "Secret Telescope")["id"])

    locked = auth_client.get("/api/v1/vault/status").get_json()

    assert locked == empty == {"configured": True, "locked": True, "hiddenCount": None,
                               "unlockedUntil": None}
    opened = auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"}).get_json()
    assert opened["hiddenCount"] == 1 and "Secret Telescope" not in str(opened)
    assert auth_client.post("/api/v1/vault/lock", json={}).get_json() == empty


def test_status_counts_what_was_hidden_before_a_passphrase_was_necessary(auth_client, app):
    """The one exception: without the count nothing says that there is something to get back."""
    _hide(app, _item(auth_client, "Secret Telescope")["id"])

    assert auth_client.get("/api/v1/vault/status").get_json()["hiddenCount"] == 1


def test_status_says_when_the_unlock_ends(auth_client, app):
    _unlock(auth_client)

    until = auth_client.get("/api/v1/vault/status").get_json()["unlockedUntil"]

    left = datetime.fromisoformat(until) - datetime.now(timezone.utc)
    assert timedelta(hours=11, minutes=59) < left <= timedelta(hours=12)
    with app.app_context():
        db.session.query(VaultUnlock).one().expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.session.commit()
    after = auth_client.get("/api/v1/vault/status").get_json()
    assert after["locked"] is True and after["unlockedUntil"] is None


def test_no_locked_answer_says_whether_the_vault_holds_anything(auth_client, app):
    """The writes the GET sweep doesn't make, against a full and an empty vault."""
    _set_phrase(auth_client)

    def answers():
        out = [(r.status_code, r.get_json()) for r in (
            auth_client.post("/api/v1/vault/lock", json={}),
            auth_client.post("/api/v1/vault/reset", json={}),
            auth_client.post("/api/v1/vault/reset", json={"confirm": True}),
            *(auth_client.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": n})
              for n in (0, 1, 2)),
            auth_client.post("/api/v1/vault/unlock", json={"phrase": "wrong guess"}),
            auth_client.post("/api/v1/migrate/postgres", json={"targetUrl": "postgresql://h/d"}))]
        with app.test_request_context():
            gid = db.session.query(Group).one().id
        return [*out, _tool_in_a_request(app, gid, "lock_items")]

    empty = answers()
    _hide(app, _item(auth_client, "Secret Telescope")["id"])

    assert answers() == empty
    assert [status for status, _ in empty[:-1]] == [200, 200, 422, 409, 409, 409, 403, 403]
    done = [auth_client.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": None})]
    _set_phrase(auth_client)
    done.append(auth_client.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": None}))
    assert done[0].get_json() == done[1].get_json(), "a full and an empty vault reset alike"
    assert done[0].status_code == 200


def _tool_in_a_request(app, gid, name, **args):
    with app.test_request_context():
        return _tool(gid, name, **args)


def test_export_contains_them_only_when_unlocked(auth_client, app):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")

    locked = auth_client.get("/api/v1/items/export").get_data(as_text=True)
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    unlocked = auth_client.get("/api/v1/items/export").get_data(as_text=True)

    assert "Secret Telescope" not in locked, "a locked export leaked the vault"
    assert "Secret Telescope" in unlocked, "an unlocked export lost the vault"


# ---- the agent surface -----------------------------------------------------

def _tool(gid, name, **args):
    from app.services.ai.agent import execute_tool
    return execute_tool(gid, name, args)


def test_a_csv_round_trip_keeps_a_hidden_item_hidden(auth_client, app):
    """An unlocked export is how the README says to take a complete copy. Restoring it brought
    the hidden items back in plain view, the same way undoing a merge used to."""
    _secret(auth_client, app)
    _item(auth_client, "Ordinary Hammer")
    _unlock(auth_client)
    exported = auth_client.get("/api/v1/items/export").get_data(as_text=True)
    assert "Secret Telescope" in exported
    for item in auth_client.get("/api/v1/items").get_json()["items"]:
        assert auth_client.delete(f"/api/v1/items/{item['id']}").status_code == 204

    r = auth_client.post("/api/v1/items/import", json={"data": exported})

    assert r.status_code == 201, r.get_data(as_text=True)
    auth_client.post("/api/v1/vault/lock", json={})
    listed = auth_client.get("/api/v1/items").get_data(as_text=True)
    assert "Secret Telescope" not in listed and "Ordinary Hammer" in listed
    with app.app_context():
        assert [i.name for i in db.session.query(Item).filter_by(hidden=True)] == ["Secret Telescope"]


def test_a_csv_with_no_hidden_column_hides_nothing(auth_client):
    """A homebox export, or one from before this column."""
    r = auth_client.post("/api/v1/items/import", json={"data": "HB.name\nOrdinary Hammer\n"})

    assert r.status_code == 201, r.get_data(as_text=True)
    assert auth_client.get("/api/v1/vault/status").get_json()["hiddenCount"] == 0


def test_agent_can_hide_then_unlock_and_lock(auth_client, app, gid):
    item = _item(auth_client, "Secret Telescope")
    _set_phrase(auth_client, "open sesame")

    with app.app_context():
        assert _tool(gid, "hide_item", name_or_id="Secret Telescope")["hidden"]
        db.session.commit()
    assert "Secret Telescope" not in auth_client.get("/api/v1/items").get_data(as_text=True)

    r = auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    assert r.status_code == 200
    assert "Secret Telescope" in auth_client.get("/api/v1/items").get_data(as_text=True)
    assert item["id"]


def test_agent_asks_for_the_phrase_instead_of_guessing(auth_client, app, gid):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")

    with app.app_context():
        out = _tool(gid, "unhide_items")            # no phrase supplied

    assert out.get("needsPassphrase") is True
    assert "Secret Telescope" not in auth_client.get("/api/v1/items").get_data(as_text=True)


def test_agent_wrong_phrase_reveals_nothing(auth_client, app, gid):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")

    with app.app_context():
        out = _tool(gid, "unhide_items", phrase="not it")

    assert out.get("unlocked") is False
    assert "Secret Telescope" not in auth_client.get("/api/v1/items").get_data(as_text=True)


def test_agent_list_hidden_is_empty_while_locked(auth_client, app, gid):
    """P101 decision 1: a locked vault lists nothing, list_hidden included —
    getting an item back means unlocking first."""
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])

    with app.app_context():
        rows = _tool(gid, "list_hidden")

    assert rows == []


def test_agent_read_tools_do_not_leak_a_hidden_item(auth_client, app, gid):
    _item(auth_client, "Ordinary Telescope")
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])

    with app.app_context():
        found = _tool(gid, "search_items", query="Telescope")
        got = _tool(gid, "get_item", name_or_id="Secret Telescope")

    assert "Secret Telescope" not in str(found), "agent search leaked the vault"
    assert got.get("error"), "agent get_item returned a hidden item"


def test_logout_relocks_the_vault(auth_client, app):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    _set_phrase(auth_client, "open sesame")
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    assert "Secret Telescope" in auth_client.get("/api/v1/items").get_data(as_text=True)

    auth_client.post("/api/v1/users/logout")

    assert "Secret Telescope" not in auth_client.get("/api/v1/items").get_data(as_text=True)


# ---- adversarial: the leaks a per-surface list can miss ---------------------
# Written after reviewing the diff by hand: the parametrised test above walks
# LIST endpoints, so it cannot catch a fetch that needs the id. Knowing an id is
# not authorisation — ids appear in old exports, QR tags and old links.

def test_direct_fetch_by_id_does_not_reveal_a_hidden_item(auth_client, app):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])

    r = auth_client.get(f"/api/v1/items/{secret['id']}")

    assert r.status_code == 404, "fetching by id walked straight past the vault"
    assert "Secret Telescope" not in r.get_data(as_text=True)


def test_hidden_item_is_not_in_statistics_totals(auth_client, app):
    _item(auth_client, "Ordinary Telescope", purchasePrice="10.00")
    secret = _item(auth_client, "Secret Telescope", purchasePrice="999.00")
    _hide(app, secret["id"])

    r = auth_client.get("/api/v1/groups/statistics")
    stats = r.get_json()

    assert r.status_code == 200 and stats["totalItemPrice"] == 10.0
    assert not _figure_in(json.dumps(stats), "999"), \
        f"a hidden item's value leaked into totals: {stats}"


def test_hidden_item_is_not_reachable_through_sibling_routes(auth_client, app):
    """attachments / holdings / maintenance / checkout all fetch by id."""
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])
    sid = secret["id"]

    for label, resp in {
        "attachments": auth_client.get(f"/api/v1/items/{sid}/attachments"),
        "holdings": auth_client.get(f"/api/v1/items/{sid}/holdings"),
        "maintenance": auth_client.get(f"/api/v1/items/{sid}/maintenance"),
        "checkout": auth_client.post(f"/api/v1/items/{sid}/checkout", json={"to": "x"}),
    }.items():
        assert resp.status_code in (404, 405), \
            f"{label} reached a hidden item ({resp.status_code})"


def test_a_holding_does_not_expose_its_hidden_item(auth_client, app):
    """A holding is a window onto its item — reaching one would surface the
    item's placement, and through it the item."""
    secret = _item(auth_client, "Secret Telescope")
    rows = auth_client.get(f"/api/v1/items/{secret['id']}/holdings").get_json()
    rows = rows["items"] if isinstance(rows, dict) else rows
    hid = rows[0]["id"]
    _hide(app, secret["id"])

    # /holdings/<id>/move is the route that acts on one holding by id.
    r = auth_client.post(f"/api/v1/holdings/{hid}/move", json={"quantity": 1})

    assert r.status_code == 404, "a holding leaked its hidden item"


def test_hidden_item_is_not_in_the_spend_buckets(auth_client, app):
    secret = _item(auth_client, "Secret Telescope",
                   purchasePrice="999.00", purchaseDate="2026-01-15")
    _hide(app, secret["id"])

    r = auth_client.get("/api/v1/groups/statistics/purchase-price")

    assert r.status_code == 200
    assert not _figure_in(r.get_data(as_text=True), "999"), \
        "a hidden item's spend leaked into the buckets"


def test_a_hidden_item_cannot_be_added_to_a_bin(auth_client, app):
    """Accepting the write would confirm the item exists."""
    b = auth_client.post("/api/v1/bins", json={"name": "Crate"}).get_json()
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])

    r = auth_client.put(f"/api/v1/bins/{b['id']}/items/{secret['id']}")

    assert r.status_code == 404, "a hidden item was reachable through a bin write"


# ---- the sweep: EVERY registered GET route, not a list I remembered ---------
# It walks the URL map, so a new route is covered without anyone remembering to add
# it, but a walk only proves anything about rows and arguments it actually has. The
# earlier version ran green for months past the QR tag routes (its fixture never made
# a tag) and past GET /assets/<asset_id> (it silently skipped any argument it could
# not fill). So the fixture is checked against the models, an unfilled argument is a
# failure, a query parameter nobody has declared is a failure, and every route has to
# show the hidden item once the vault is open.

MARK = "Zqxjvault"

# A GET route the sweep does not call needs a reason here, and a route that is
# neither called nor listed fails it.
_SWEEP_SKIPS = {}

# Every path argument of a GET route, or the rule it differs for. A new argument
# fails the sweep until it has a real value here.
def _sweep_args(w):
    return {
        "item_id": [w.secret, w.child_of_secret, w.parent_of_secret],
        "bin_id": [w.bin, w.lockbox],
        "location_id": [w.loc, w.attic],
        "label_id": [w.label, w.secret_label],
        "tag_id": [w.item_tag, w.external_tag, w.bin_tag, w.location_tag],
        "document_id": [w.photo_doc, w.file_doc, w.video_doc, w.job_video_doc, w.bin_doc],
        "session_id": [w.session],
        "job_id": [w.job],
        "stocktake_id": [w.stocktake, w.applied_stocktake],
        "asset_id": [w.asset, str(w.asset_number)],
        "code": [w.item_token, w.external_code, w.barcode],
        "value": [w.item_token, w.external_code],
        "path": ["some/spa/route"],
        # Every registered report, so a new one is swept the day it is added.
        "report_id": [spec.id for spec in REPORTS],
    }


def _sweep_rule_args(w):
    return {
        "/api/v1/items/<item_id>/attachments/<attachment_id>": {
            "item_id": [w.secret], "attachment_id": [w.photo, w.file]},
        "/api/v1/bins/<bin_id>/attachments/<attachment_id>": {
            "bin_id": [w.bin], "attachment_id": [w.bin_photo]},
        "/api/v1/videos/<attachment_id>/stream": {"attachment_id": [w.video, w.job_video]},
        # Asks product databases, not the inventory. Answers 409 with lookups off.
        "/api/v1/items/identify/<code>": {"code": ["5012345678900"]},
    }


# The query parameters a route asks for are watched as the sweep walks it (_params_read),
# and each is then sent with every value here: a handle on a hidden row, or a value that
# opens a branch. A parameter in neither table fails the sweep, so a new `?id=` has to be
# declared, and is then tried on every route that reads it.
def _param_values(w):
    return {
        "q": [MARK, w.secret, "Crate", "Shed", "Lockbox", "Attic"],
        "name": [MARK],
        "exclude": [w.secret],
        "field": [f"{MARK} field"],
        "labels": [w.secret_label],
        "bins": [w.lockbox],
        "locations": [w.attic],
        "location": [w.loc, w.attic],
        "label": [w.label, w.secret_label],
        "onlyHidden": ["true"],
        "includeArchived": ["true"],
        "orderBy": ["assetId", "purchasePrice"],
        "status": ["accepted", "scheduled"],
        "kind": ["cluster", "item"],
        "thumb": ["1"],
        # A completeness gap: the hidden item lacks some of these facts, so each narrows the
        # list to a set that would include it.
        "missing": [f.lower() for f in COMPLETENESS_FIELDS],
        # The hidden item expires soon, so this narrows the list to a set including it.
        "expiring": ["true"],
        "includeSubLocations": ["true"],
        # Only read with a q that matches nothing: see _param_combinations.
        "near": ["true"],
    }


_PARAMS_WITHOUT_HANDLES = {
    # Paging and sort direction.
    "limit", "page", "pageSize", "order",
    # /ha/calendar's range, opened wide in _param_combinations.
    "start", "end",
    # When an item was made, for the items of one import. Narrows a list that the vault
    # has already filtered; test_csv_import_undo.py has a hidden item in the range.
    "createdFrom", "createdTo",
    # /qrcode draws what it is given, from no table.
    "data",
    # Narrow what the routes above already walk, by something other than an item.
    "filterChildren", "negateTags", "types",
    # Only ever read together with another parameter: see _param_combinations.
    "targetId", "type", "similar",
}


# What one parameter at a time can't reach: /resolve looks up a bin only when told to,
# and /qr-tags filters on a target only given its kind.
def _param_combinations(w):
    return {
        "/api/v1/resolve": [f"?q={w.bin}&type=bin", f"?q={w.loc}&type=location"],
        "/api/v1/qr-tags": [f"?kind=item&targetId={w.secret}"],
        # The plural matches no name exactly, so this reaches the near matches, which would
        # find the hidden item by its stem.
        "/api/v1/items": [f"?labels={w.secret_label}&negateTags=true", f"?q={MARK}s&similar=true",
                          f"?q={MARK[:-2]}t&similar=true"],
        # The marker spelled wrong: "did you mean" must not finish it.
        "/api/v1/search": [f"?q={MARK[:-2]}t&near=true"],
        "/api/v1/ha/calendar": ["?start=2020-01-01&end=2040-01-01"],
    }


# Open the vault and these routes show the hidden item's marker: the proof that the
# fixture and arguments reach its data, rather than a 404 for the wrong reason.
_SHOWN_WHEN_UNLOCKED = {
    "/api/v1/assets/<asset_id>",
    "/api/v1/backup",
    "/api/v1/barcode/<code>",
    "/api/v1/bins/<bin_id>",
    "/api/v1/chat/sessions",
    "/api/v1/chat/sessions/<session_id>",
    "/api/v1/checkouts",
    "/api/v1/documents/<document_id>",
    "/api/v1/items",
    "/api/v1/items/<item_id>",
    "/api/v1/items/<item_id>/attachments/<attachment_id>",
    "/api/v1/items/<item_id>/checkout",
    "/api/v1/items/<item_id>/events",
    "/api/v1/items/<item_id>/holdings",
    "/api/v1/items/<item_id>/maintenance",
    "/api/v1/items/<item_id>/path",
    "/api/v1/items/export",
    "/api/v1/items/fields",
    "/api/v1/items/fields/values",
    "/api/v1/items/suggest-placement",
    "/api/v1/labels/<label_id>",
    "/api/v1/locations/<location_id>",
    "/api/v1/maintenance",
    "/api/v1/qr-tags",
    "/api/v1/qr-tags/<tag_id>",
    "/api/v1/qr-tags/resolve/<path:value>",
    "/api/v1/reporting/bill-of-materials",
    "/api/v1/reports/<report_id>",
    "/api/v1/reports/<report_id>.csv",
    "/api/v1/resolve",
    "/api/v1/restock",
    "/api/v1/search",
    "/api/v1/stocktakes/<stocktake_id>",
    "/api/v1/suggestions",
    "/api/v1/trash",
    "/api/v1/videos/<attachment_id>/stream",
}

# A locked vault answers exactly as if the hidden item did not exist, apart from these.
_ALLOWED_TO_DIFFER = {
    "/api/v1/changes": "a cursor: a hidden item's edit moves it, but a timestamp is not "
                       "contents (see its docstring)",
    "/api/v1/users/refresh": "a fresh JWT on every call",
    "/api/v1/ready": "reports a database latency in milliseconds",
}


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "PNG")
    return buf.getvalue()


def _upload(c, path, filename, body, **form):
    r = c.post(path, data={"file": (io.BytesIO(body), filename), **form},
               content_type="multipart/form-data")
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()


def _vault_world(c, app):
    """One hidden item with a row in every table that points at items (checked by
    _assert_every_item_table_has_a_hidden_row, against the models), plus visible
    neighbours sharing its bin, label and location and a bin, label and location that
    hold nothing else, so a count or total reveals it. The passphrase is set."""
    def post(path, **body):
        r = c.post(f"/api/v1{path}", json=body)
        assert r.status_code == 201, (path, r.get_data(as_text=True))
        return r.get_json()

    _set_phrase(c)
    loc = post("/locations", name="Shed")
    attic = post("/locations", name="Attic")
    box = post("/bins", name="Crate", locationId=loc["id"])
    lockbox = post("/bins", name="Lockbox", locationId=loc["id"])
    label = post("/labels", name="tools")
    secret_label = post("/labels", name="valuables")
    post("/items", name="Plain Hammer", binId=box["id"], labelIds=[label["id"]])
    parent = post("/items", name="Plain Cabinet")
    plain = post("/items", name="Plain Saw", locationId=loc["id"], labelIds=[label["id"]])
    soon = (datetime.utcnow() + timedelta(days=20)).isoformat()
    secret = post(
        "/items", name=f"{MARK} Telescope", description=f"{MARK} desc", notes=f"{MARK} note",
        binId=box["id"], labelIds=[label["id"], secret_label["id"]], serialNumber=MARK,
        modelNumber=MARK, manufacturer=MARK, purchaseFrom=MARK, purchasePrice="999.00",
        purchaseDate="2026-01-15", warrantyExpires=soon, warrantyDetails=MARK,
        expiresOn=soon,  # every expiry surface (digest, HA, ?expiring=) must miss it
        barcode="5012345678900", quantity=1, minQuantity=50, parentId=parent["id"],
        fields=[{"name": f"{MARK} field", "type": "text", "textValue": f"{MARK} value"}])
    sid = secret["id"]
    child = post("/items", name="Plain Eyepiece", parentId=sid)

    # The largest placement is the primary, so its bin and location are the ones the
    # item points at: Lockbox, in a bin holding nothing else.
    holdings = [post(f"/items/{sid}/holdings", binId=lockbox["id"], quantity=5, notes=MARK),
                post(f"/items/{sid}/holdings", locationId=attic["id"], quantity=1)]
    entry = post(f"/items/{sid}/maintenance", name=f"{MARK} service",
                 description=f"{MARK} how", scheduledDate="2020-02-01")
    # Counted before it is lent out: a lent-out item can't be. So the open count holds a
    # line for it, and a conflict.
    stocktake = post("/stocktakes", locationId=loc["id"])
    holding_id = holdings[0]["holdings"][0]["id"]
    counted = c.post(f"/api/v1/stocktakes/{stocktake['id']}/lines",
                     json={"holdingId": holding_id, "outcome": "missing", "recorded": next(
                         r["recorded"] for r in stocktake["rows"] if r["holdingId"] == holding_id)})
    assert counted.status_code == 200, counted.get_data(as_text=True)
    assert c.post(f"/api/v1/items/{sid}/checkout",
                  json={"person": MARK, "due": "2020-03-01"}).status_code == 200

    owner_path = f"/api/v1/items/{sid}/attachments"
    photo = _upload(c, owner_path, f"{MARK}.png", _png(),
                    type="photo", name=f"{MARK}.png")["attachments"][-1]
    file = _upload(c, owner_path, f"{MARK}.txt", MARK.encode(),
                   type="attachment", name=f"{MARK}.txt")["attachments"][-1]
    video = _upload(c, f"/api/v1/items/{sid}/videos", f"{MARK}.mp4", MARK.encode(),
                    title=f"{MARK} clip")
    job_video = _upload(c, f"/api/v1/items/{sid}/maintenance/{entry['id']}/videos",
                        f"{MARK}2.mp4", MARK.encode(), title=f"{MARK} how-to")
    post(f"/items/{sid}/videos", url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
         title=f"{MARK} link")
    bin_photo = _upload(c, f"/api/v1/bins/{box['id']}/attachments", "crate.png", _png(),
                        type="photo", name="crate.png")["attachments"][-1]

    item_tag = post("/qr-tags", kind="item", targetId=sid, description=f"{MARK} tag")
    external = post("/qr-tags", kind="item", targetId=sid, source="external",
                    code="TAG-4711")
    bin_tag = post("/qr-tags", kind="bin", targetId=box["id"])
    location_tag = post("/qr-tags", kind="location", targetId=loc["id"])

    with app.app_context():
        gid = db.session.get(Item, sid).group_id
        job = Job(kind="enrich", status="done", group_id=gid,
                  result=json.dumps({"described": 1, "scanned": 1, "remaining": 0}))
        session = ChatSession(title=f"where is my {MARK}", group_id=gid)
        cluster = AiSuggestion(kind="cluster", status="pending", label=f"{MARK} group",
                               rationale=f"{MARK} why", group_id=gid,
                               payload=json.dumps({"itemIds": [sid, plain["id"]]}))
        categorize = AiSuggestion(kind="categorize", status="pending", label=f"{MARK} sort",
                                  rationale=f"{MARK} why", item_id=sid, group_id=gid)
        accepted = AiSuggestion(kind="categorize", status="accepted", label=f"{MARK} kept",
                                item_id=sid, group_id=gid)
        db.session.add_all([job, session, cluster, categorize, accepted])
        applied_stocktake = Stocktake(group_id=gid, bin_id=lockbox["id"], status="applied",
                                      finished_at=datetime.utcnow())
        applied_stocktake.lines.append(StocktakeLine(
            item_id=sid, holding_id=holding_id, counted_quantity=7, recorded_quantity=5,
            applied=True))
        db.session.add(applied_stocktake)
        db.session.flush()
        db.session.add_all([
            ChatMessage(role="user", content=f"where is my {MARK}?", position=0,
                        session_id=session.id),
            ChatMessage(role="assistant", content="It is in the shed.", position=1,
                        session_id=session.id, tool_trace=json.dumps([{
                            "tool": "search_items", "args": {"query": "that"},
                            "result": [{"id": sid, "name": f"{MARK} Telescope"}]}])),
        ])
        db.session.commit()
        job_id, session_id, cluster_id, categorize_id, applied_id = (
            job.id, session.id, cluster.id, categorize.id, applied_stocktake.id)

    with app.app_context():
        # No route sets these directly, and a marker can't show up from a column left empty.
        row = db.session.get(Item, sid)
        row.sold_to, row.sold_notes, row.search_text, row.import_ref = MARK, MARK, MARK, MARK
        db.session.commit()
        # The event log is a table with a path to items like any other: the hidden
        # item's event, written the way every path writes it — log_event, the only
        # writer — with the signed-in user as the actor. The marker rides in the new
        # value, so a route that ever exposes events fails the sweep while locked.
        g.current_user = db.session.query(User).first()
        history.log_event(db.session, row, "edit", field="name",
                          old="Plain Telescope", new=row.name)
        db.session.commit()
        # And two that are in the Trash: a hidden item can be deleted while the vault is open.
        trashed = []
        for n in (1, 2):
            old = Item(name=f"{MARK} Trashed {n}", group_id=gid, hidden=True)
            db.session.add(old)
            db.session.flush()
            trashed.append(trash.trash_item(old, db.session.query(User).first())[0].id)
        db.session.commit()
    _hide(app, sid)
    return SimpleNamespace(
        trashed=trashed[0], also_trashed=trashed[1],
        secret=sid, asset=secret["assetId"], barcode=secret["barcode"],
        asset_number=int(secret["assetId"].replace("-", "")),
        child_of_secret=child["id"], parent_of_secret=parent["id"],
        bin=box["id"], lockbox=lockbox["id"], loc=loc["id"], attic=attic["id"],
        label=label["id"], secret_label=secret_label["id"],
        holding=holding_id, entry=entry["id"],
        stocktake=stocktake["id"], applied_stocktake=applied_id, line=counted.get_json()["id"],
        photo=photo["id"], photo_doc=photo["document"]["id"],
        file=file["id"], file_doc=file["document"]["id"],
        video=video["id"], video_doc=video["document"]["id"],
        job_video=job_video["id"], job_video_doc=job_video["document"]["id"],
        bin_photo=bin_photo["id"], bin_doc=bin_photo["document"]["id"],
        item_tag=item_tag["id"], item_token=item_tag["token"],
        external_tag=external["id"], external_code=external["code"],
        bin_tag=bin_tag["id"], location_tag=location_tag["id"],
        session=session_id, job=job_id, cluster=cluster_id, categorize=categorize_id)


# Tables _vault_world leaves empty, because they can't hold a hidden item's data. The
# fixture check fails on any other empty table, and on an entry here that has a row.
_TABLES_WITHOUT_ITEMS = {
    "app_settings": "instance settings",
    "api_tokens": "credentials",
    "auth_tokens": "credentials",
    "group_invitations": "credentials",
    "notifiers": "where a digest goes, and a digest never names a hidden item",
    "vault_unlocks": "which credentials are open",
    "vault_attempts": "failed-guess counters, keyed by user or household id",
}.keys()


def _assert_every_item_table_has_a_hidden_row(app, w):
    """From the models, not from memory: a new table with a path to items has to get a
    row in the fixture, or the sweep could not see what it holds."""
    with app.app_context():
        reached = {"items": {w.secret}}
        rows = {}
        frontier = ["items"]
        while frontier:
            parent = frontier.pop()
            for table in db.metadata.sorted_tables:
                for fk in table.foreign_keys:
                    if fk.column.table.name != parent:
                        continue
                    found = db.session.execute(
                        select(table).where(fk.parent.in_(reached[parent]))).mappings().all()
                    rows[f"{table.name}.{fk.parent.name}"] = len(found)
                    if "id" in table.c and table.name not in reached:
                        reached[table.name] = {r["id"] for r in found}
                        frontier.append(table.name)
    assert rows, "the walk over the models found nothing"
    empty = sorted(k for k, n in rows.items() if not n)
    assert empty == [], (f"no row for the hidden item in {empty}: give it one in "
                         "_vault_world, or the sweep can't see what that table holds")
    # Ids also travel without a foreign key (a suggestion's payload, a chat trace), and a
    # new table doing that has no path to items to follow. So every table gets a look.
    with app.app_context():
        unfilled = {t.name for t in db.metadata.sorted_tables
                    if not db.session.execute(select(t).limit(1)).first()}
    assert unfilled == _TABLES_WITHOUT_ITEMS, (
        f"tables with no row in _vault_world: {unfilled - _TABLES_WITHOUT_ITEMS}, or a stale "
        f"entry: {_TABLES_WITHOUT_ITEMS - unfilled}. Give it a row naming the hidden item, "
        "or list it with why it can't hold one.")


def _sweep_urls(app, w):
    """Every GET route as concrete URLs, as (rule, url). Fails on an argument that has
    no value, rather than skipping the route."""
    args, by_rule, queries = _sweep_args(w), _sweep_rule_args(w), _param_combinations(w)
    urls, unfilled = [], []
    for rule in app.url_map.iter_rules():
        template = str(rule.rule)
        if "GET" not in rule.methods or template in _SWEEP_SKIPS:
            continue
        values = {**args, **by_rule.get(template, {})}
        missing = rule.arguments - set(values)
        if missing:
            unfilled.append((template, sorted(missing)))
            continue
        names = sorted(rule.arguments)
        for combo in product(*(values[n] for n in names)):
            filled = dict(zip(names, combo))
            path = re.sub(r"<(?:[^:<>]+:)?([^<>]+)>", lambda m: str(filled[m.group(1)]), template)
            urls.extend((template, path + q) for q in ["", *queries.get(template, [])])
    assert unfilled == [], (f"these GET routes take an argument the sweep can't fill: "
                            f"{unfilled}. Give it a real value in _sweep_args, or list "
                            "the route in _SWEEP_SKIPS with the reason.")
    stale = (set(by_rule) | set(queries)) - {rule for rule, _ in urls}
    assert not stale, f"the sweep's tables name routes that no longer exist: {stale}"
    return urls


_VOLATILE_HEADERS = {"Date", "X-Request-Id"}


def _readable(r) -> bytes:
    """A response's body, with a ZIP opened: its compressed bytes would pass any check for
    a marker. Text sits uncompressed in the SQLite file inside, so a marker is found there."""
    body = r.get_data()
    if r.mimetype != "application/zip":
        return body
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        return b"\n".join(name.encode() + b"\n" + zf.read(name) for name in zf.namelist())


def _walk(c, urls):
    """{(rule, url): (status, body + headers)}: a count or a file name can leave in a
    header as easily as in the body."""
    out = {}
    for rule, url in urls:
        r = c.get(url)
        headers = sorted(f"{k}: {v}" for k, v in r.headers if k not in _VOLATILE_HEADERS)
        out[rule, url] = (r.status_code, _readable(r) + "\n".join(headers).encode())
    return out


def _params_read(app, c, urls) -> dict:
    """{rule: the query parameters its route asked for}, watched while it answers."""
    reads = defaultdict(set)

    class _WatchedArgs(ImmutableMultiDict):
        def _note(self, key):
            reads[str(request.url_rule)].add(key)

        def __getitem__(self, key):
            self._note(key)
            return super().__getitem__(key)

        def getlist(self, key, type=None):
            self._note(key)
            return super().getlist(key, type)

        def __contains__(self, key):
            self._note(key)
            return super().__contains__(key)

    class _WatchedRequest(app.request_class):
        parameter_storage_class = _WatchedArgs

    plain, app.request_class = app.request_class, _WatchedRequest
    try:
        _walk(c, urls)
    finally:
        app.request_class = plain
    return reads


def _sweep_urls_with_params(app, c, w):
    """`_sweep_urls`, plus each route's URLs with every value of every parameter it reads.
    Twice over, as one parameter can open a branch that reads another."""
    values = _param_values(w)
    base = _sweep_urls(app, w)
    urls = base
    for _ in range(2):
        reads = _params_read(app, c, urls)
        undeclared = sorted((rule, p) for rule, names in reads.items()
                            for p in names - values.keys() - _PARAMS_WITHOUT_HANDLES)
        assert undeclared == [], (
            f"these routes read query parameters the sweep doesn't know: {undeclared}. Say "
            "what can reach a hidden row through one in _param_values, or list it in "
            "_PARAMS_WITHOUT_HANDLES with why it can't.")
        urls = base + [(rule, f"{url}{'&' if '?' in url else '?'}{p}={quote(v)}")
                       for rule, url in base
                       for p in reads.get(rule, ()) & values.keys() for v in values[p]]
    stale = (values.keys() | _PARAMS_WITHOUT_HANDLES) - {p for names in reads.values() for p in names}
    assert not stale, f"the sweep's tables name parameters no route reads: {stale}"
    return urls


def test_no_registered_get_route_leaks_a_hidden_item(auth_client, app):
    """Walks the URL map rather than a hand-written list of surfaces.

    Written after a hand audit found six leaks the parametrised test above could
    not reach: bin/label/location detail pages expand items through a
    RELATIONSHIP (which a query-level filter never sees), and maintenance
    reaches the item through its entry. A future endpoint that forgets the vault
    fails here without anyone remembering to add it.
    """
    app.config["BARCODE_LOOKUP"] = False  # /items/identify must never go online here
    w = _vault_world(auth_client, app)
    _assert_every_item_table_has_a_hidden_row(app, w)
    urls = _sweep_urls_with_params(app, auth_client, w)

    locked = _walk(auth_client, urls)

    assert {r for r, _ in urls} | set(_SWEEP_SKIPS) == {
        str(r.rule) for r in app.url_map.iter_rules() if "GET" in r.methods
    }, "a GET route was neither walked nor listed in _SWEEP_SKIPS"
    assert set(_SWEEP_SKIPS) <= {str(r.rule) for r in app.url_map.iter_rules()}, \
        "_SWEEP_SKIPS names a route that no longer exists"
    broken = sorted((url, s) for (_, url), (s, _) in locked.items() if s >= 500)
    assert broken == [], f"these routes crashed while locked: {broken}"
    leaks = sorted(url for (_, url), (_, body) in locked.items() if MARK.encode() in body)
    assert leaks == [], f"hidden item leaked from: {leaks}"

    # The control: the same URLs, vault open. A route whose argument was wrong would
    # have 404'd above for the wrong reason, and a fixture that missed its rows would
    # leave nothing to find.
    assert auth_client.post("/api/v1/vault/unlock",
                            json={"phrase": "open sesame"}).status_code == 200
    opened = _walk(auth_client, urls)
    wrong = sorted((url, s) for (rule, url), (s, _) in opened.items()
                   if "<" in rule and s != 200 and not rule.endswith("/identify/<code>")
                   # The digest has no filters and says so, vault open or not.
                   and not (s == 422 and "/reports/attention" in url)
                   # Only one report can be narrowed to a gap, and the others say so.
                   and not (s == 422 and "missing=" in url and "/completeness" not in url))
    assert wrong == [], f"never really reached with these arguments: {wrong}"
    shown = {rule for (rule, _), (_, body) in opened.items() if MARK.encode() in body}
    assert _SHOWN_WHEN_UNLOCKED - shown == set(), (
        f"the sweep isn't reaching the hidden item through: {_SHOWN_WHEN_UNLOCKED - shown}")


def _forget_hidden_item(app, w):
    """What a confirmed reset does, so the comparison below also checks what it leaves. The
    passphrase goes back: a locked vault with nothing in it must answer as a full one."""
    with app.app_context():
        group = db.session.get(Item, w.secret).group
        phrase = group.vault_passphrase_hash
        vault.destroy_hidden(group)
        group.vault_passphrase_hash = phrase
        db.session.commit()


_VOLATILE = re.compile(rb'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)?'
                       rb'|"requestId": ?"[^"]*"')


def test_a_locked_vault_answers_as_if_the_hidden_item_did_not_exist(auth_client, app):
    """The same URLs, before and after really deleting the item. This is what catches
    what no marker can: a count, a total, or an id used to probe for it (a 200, a 409
    or a 204 where something absent would be a 404), and it catches over-blocking too:
    hiding one item must not take its neighbours with it."""
    app.config["BARCODE_LOOKUP"] = False  # /items/identify must never go online here
    w = _vault_world(auth_client, app)
    urls = _sweep_urls_with_params(app, auth_client, w)

    locked = _walk(auth_client, urls)
    _forget_hidden_item(app, w)
    gone = _walk(auth_client, urls)

    def stable(answer):
        # A reset says what it did in place of a line. Which placeholder isn't about the item.
        return answer[0], _VOLATILE.sub(b"", answer[1]).replace(vault.SEALED.encode(),
                                                                vault.WITHHELD.encode())

    differ = {url: (answer[1][:300], gone[rule, url][1][:300])
              for (rule, url), answer in locked.items()
              if rule not in _ALLOWED_TO_DIFFER and stable(answer) != stable(gone[rule, url])}
    assert differ == {}, f"while locked these answer differently because of a hidden item: {differ}"
    assert set(_ALLOWED_TO_DIFFER) <= {r for r, _ in urls}, "a stale _ALLOWED_TO_DIFFER entry"


def _client(app, bearer=None, environ=None, headers=None):
    c = app.test_client()
    if bearer:
        c.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {bearer}"
    c.environ_base.update(environ or {})
    for name, value in (headers or {}).items():
        c.environ_base["HTTP_" + name.upper().replace("-", "_")] = value
    return c


_API_KEYS = ("full key", "read-only key", "rest key", "read-only rest key",
             "integration token", "relayed mcp key", "relayed read-only mcp key")


def _api_key_client(kind, auth_client, app):
    """A client of this household holding one kind of API key. All of them are its owner's."""
    def mint(**body):
        r = auth_client.post("/api/v1/tokens", json={"name": "key", **body})
        assert r.status_code == 201, r.get_data(as_text=True)
        return r.get_json()["token"]

    if kind == "integration token":
        return _client(app, ensure_integration_token(app))
    if kind.startswith("relayed"):
        access = {"access": "read"} if "read-only" in kind else {}
        return _client(app, ensure_integration_token(app),
                       headers={"X-HBOX-Acting-Key": mint(scope="mcp", **access)})
    return _client(app, mint(**({"access": "read"} if "read-only" in kind else {}),
                             **({"scope": "rest"} if "rest" in kind else {})))


def _ingress_client(app, ha_id="ha-1"):
    """The Supervisor's peer and identity headers: how the add-on's own UI signs in."""
    return _client(app, environ={"REMOTE_ADDR": "172.30.32.2"},
                   headers={"X-Remote-User-Id": ha_id, "X-Remote-User-Name": "HA"})


@pytest.mark.parametrize("kind", _API_KEYS)
def test_no_api_key_can_take_the_whole_database(kind, auth_client, app, monkeypatch):
    """A locked key answers 404 for the hidden item and would still have downloaded it,
    the passphrase hash and its files. A read-only key is the worst of it."""
    secret = _secret(auth_client, app)
    c = _api_key_client(kind, auth_client, app)
    monkeypatch.setattr("app.services.db_copy.migrate_sqlite_to_postgres", _must_not_run)
    assert c.get(f"/api/v1/items/{secret['id']}").status_code == 404
    assert c.get("/api/v1/me").status_code == 200, "this key isn't reaching the app at all"

    backup = c.get("/api/v1/backup")
    migrate = c.post("/api/v1/migrate/postgres", json={"targetUrl": "postgresql://h/d"})
    refresh = c.get("/api/v1/users/refresh")   # a session it could then do either with

    assert backup.status_code == migrate.status_code == refresh.status_code == 403
    for body in (backup, migrate):
        assert "Secret Telescope" not in body.get_data(as_text=True)
    assert "token" not in refresh.get_json()


def test_a_key_cannot_change_the_password_for_a_session(auth_client, app):
    """It answers with a session, and that session isn't an API key: it could then take
    what is refused above. Without the password it was an oracle for finding it, and the
    real owner would have been signed out and locked out."""
    c = _api_key_client("full key", auth_client, app)

    r = c.put("/api/v1/users/change-password", json={"current": "password", "new": "stolen-password"})

    assert r.status_code == 403, r.get_data(as_text=True)
    assert "token" not in r.get_json()
    assert auth_client.post("/api/v1/users/login", json={
        "username": "t@t.com", "password": "password"}).status_code == 200


def test_a_key_cannot_change_the_email_the_owner_signs_in_with(auth_client, app):
    """No password needed, and it locks them out just as well."""
    c = _api_key_client("full key", auth_client, app)

    assert c.put("/api/v1/users/self", json={"email": "stolen@example.com"}).status_code == 403
    assert auth_client.post("/api/v1/users/login", json={
        "username": "t@t.com", "password": "password"}).status_code == 200


def _must_not_run(*_a, **_k):
    raise AssertionError("the database was copied")


@pytest.mark.parametrize("who", ["session", "ingress"])
def test_only_a_signed_in_owner_can_take_the_whole_database(who, auth_client, app):
    """The owner's way to a full copy stays, and it stays the owner's: a member can't."""
    from app.models import User
    _secret(auth_client, app)
    c = auth_client if who == "session" else _ingress_client(app)
    _unlock(c)

    r = c.get("/api/v1/backup")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert "homehoard.db" in zipfile.ZipFile(io.BytesIO(r.get_data())).namelist()
    # Past the guard: it asks for a target rather than refusing the credential.
    assert c.post("/api/v1/migrate/postgres", json={}).status_code == 400
    assert c.get("/api/v1/users/refresh").status_code == 200

    with app.app_context():
        for user in db.session.query(User):
            user.is_owner = False
        db.session.commit()
    assert c.get("/api/v1/backup").status_code == 403
    assert c.post("/api/v1/migrate/postgres", json={}).status_code == 403


def test_no_other_credential_reads_a_hidden_item_while_locked(auth_client, app):
    """The main sweep runs as one signed-in session. A route could branch on who is asking,
    or a key could fail to count as locked."""
    app.config["BARCODE_LOOKUP"] = False
    w = _vault_world(auth_client, app)
    urls = _sweep_urls_with_params(app, auth_client, w)

    clients = {kind: _api_key_client(kind, auth_client, app) for kind in _API_KEYS}
    clients["ingress"] = _ingress_client(app)
    for kind, c in clients.items():
        assert c.get("/api/v1/me").status_code == 200, kind
        locked = _walk(c, urls)
        leaks = sorted(url for (_, url), (_, body) in locked.items() if MARK.encode() in body)
        assert leaks == [], f"{kind} read the hidden item from: {leaks}"
        broken = sorted((url, s) for (_, url), (s, _) in locked.items() if s >= 500)
        assert broken == [], f"{kind} crashed these routes: {broken}"


# ---- write routes: each declares how a hidden row can reach it -----------------------

# The path arguments of write routes that can name a hidden row. Any other argument has to
# be listed below, or the sweep fails.
def _write_args(w):
    return {"item_id": w.secret, "attachment_id": w.file, "entry_id": w.entry,
            "holding_id": w.holding, "tag_id": w.item_tag, "sugg_id": w.categorize,
            "document_id": w.photo_doc, "line_id": w.line, "trash_id": w.trashed}


def _write_rule_args(w):
    return {"/api/v1/videos/<attachment_id>": {"attachment_id": w.video},
            # Another one: the restore takes the first out of the Trash.
            "/api/v1/trash/<trash_id>": {"trash_id": w.also_trashed},
            # The bin the hidden item's primary placement is in, or it isn't in that bin.
            "/api/v1/bins/<bin_id>/items/<item_id>": {"bin_id": w.lockbox},
            "/api/v1/bins/<bin_id>/attachments/<attachment_id>": {"bin_id": w.bin},
            "/api/v1/stocktakes/<stocktake_id>/lines/<line_id>": {"stocktake_id": w.stocktake}}


# Name a row that isn't a hidden item's, or isn't a row.
_WRITE_ARGS_WITHOUT_HANDLES = {"bin_id", "location_id", "label_id", "notifier_id", "token_id",
                               "kind", "session_id", "inv_id", "user_id", "stocktake_id"}
# Open or not, these answer only for the bin's own attachment, never an item's.
_WRITES_NEVER_ON_A_HIDDEN_ROW = {"/api/v1/bins/<bin_id>/attachments/<attachment_id>"}


def _write_paths(app, w):
    """Every write route with a hidden row's id in its path, as (method rule, path)."""
    args, by_rule = _write_args(w), _write_rule_args(w)
    out, unknown = [], []
    for rule in app.url_map.iter_rules():
        methods = rule.methods - {"GET", "HEAD", "OPTIONS"}
        if not methods:
            continue
        unknown += [(str(rule), a) for a in rule.arguments - args.keys() - _WRITE_ARGS_WITHOUT_HANDLES]
        if not rule.arguments & args.keys():
            continue
        filled = {**args, **by_rule.get(str(rule), {})}
        path = re.sub(r"<(?:[^:<>]+:)?([^<>]+)>", lambda m: filled[m.group(1)], str(rule))
        out += [(f"{method} {rule}", path) for method in methods]
    assert unknown == [], (f"these write routes take arguments the sweep doesn't know: {unknown}."
                           " Add each to _write_args, or to _WRITE_ARGS_WITHOUT_HANDLES.")
    return out


def test_no_write_route_answers_to_a_hidden_rows_id(auth_client, app):
    """Every write route addressed by a hidden row's id answers as for an absent one: a
    200, 204, 409 or 422 confirms it exists, and the write would change an item this
    session may not see. A new write route taking one of these ids is covered by default.

    Only what is addressed by id. A write on something else can still reach a hidden item
    as a side effect, and says nothing about it: moving a parent with syncChildLocations
    moves its hidden child too."""
    w = _vault_world(auth_client, app)
    writes = _write_paths(app, w)
    hidden_rows = [*_write_args(w).values(), w.video, w.also_trashed]
    absent = str(uuid.uuid4())

    def answer(method, path):
        r = auth_client.open(path, method=method, json={})
        return r.status_code, _VOLATILE.sub(b"", r.get_data())

    for route, path in writes:
        method = route.split()[0]
        status, body = answer(method, path)
        assert status == 404, f"{route}: {status}"
        assert MARK.encode() not in body, f"{route} echoed it"
        assert (status, body) == answer(method, re.sub("|".join(hidden_rows), absent, path)), \
            f"{route} answers differently for a hidden row than for an absent one"

    assert len(writes) > 20, f"only tried {writes}"
    tried = {route for route, _ in writes}
    assert "DELETE /api/v1/videos/<attachment_id>" in tried
    assert "DELETE /api/v1/bins/<bin_id>/items/<item_id>" in tried
    assert "POST /api/v1/suggestions/<sugg_id>/accept" in tried
    assert "DELETE /api/v1/qr-tags/<tag_id>" in tried

    # The control: vault open, the same requests get past the lookup. A 404 here means the
    # 404 above was for the wrong reason, like taking an item out of a bin it isn't in.
    # In an order that leaves each its row to find: taking it out of its bin before anything
    # puts it in one, adding to a bin after the routes on a holding that would move, longer
    # paths (deeper rows) first, the deletes after all that, and the item's own last of all.
    _unlock(auth_client)
    bodies = {"POST /api/v1/items/<item_id>/merge": {"sourceId": w.child_of_secret},
              "POST /api/v1/holdings/<holding_id>/move": {"toBinId": w.lockbox}}

    def order(write):
        route, path = write
        return (route != "DELETE /api/v1/bins/<bin_id>/items/<item_id>",
                route == "DELETE /api/v1/items/<item_id>", route.startswith("DELETE"),
                route.startswith("PUT /api/v1/bins/"), -len(path))

    for route, path in sorted(writes, key=order):
        if route.split()[1] in _WRITES_NEVER_ON_A_HIDDEN_ROW:
            continue
        r = auth_client.open(path, method=route.split()[0], json=bodies.get(route, {}))
        assert r.status_code != 404 and r.status_code < 500, (
            f"{route} never really reached the hidden row: {r.status_code} {r.get_data(as_text=True)}")


# Every write route that names an item in its JSON body, and how. A route in neither this
# nor _WRITES_WITHOUT_BODY_HANDLES fails the sweep, which is the only way a body's handle
# gets found: nothing can see into one the way the URL map sees a path.
_BODY_HANDLES = {
    "POST /api/v1/items": lambda h: {"name": "New", "parentId": h},
    "PATCH /api/v1/items/<item_id>": lambda h: {"parentId": h},
    "PUT /api/v1/items/<item_id>": lambda h: {"name": "Plain Saw", "parentId": h},
    "POST /api/v1/items/undo-merge": lambda h: {"keepId": h, "source": {"name": "Copy"}, "moved": {}},
    "POST /api/v1/qr-tags": lambda h: {"kind": "item", "targetId": h},
    "POST /api/v1/stocktakes/<stocktake_id>/lines": lambda h: {
        "holdingId": h, "recorded": 1, "outcome": "missing"},
    "POST /api/v1/items/import/undo": lambda h: {"itemIds": [h]},
    "POST /api/v1/items/<item_id>/merge": lambda h: {"sourceId": h},
}
# Named by its placement, not by its own id.
_BODY_HANDLE_IS_A_HOLDING = {"POST /api/v1/stocktakes/<stocktake_id>/lines"}
_WRITES_WITHOUT_BODY_HANDLES = {f"{m} /api/v1{r}" for line in """
    POST            /actions/ensure-asset-ids
    POST            /actions/ensure-import-refs
    POST            /actions/generate-thumbnails
    POST            /actions/set-primary-photos
    POST            /actions/sweep-orphan-files
    POST            /actions/zero-item-time-fields
    POST            /bins
    DELETE,PUT      /bins/<bin_id>
    POST            /bins/<bin_id>/attachments
    DELETE,PUT      /bins/<bin_id>/attachments/<attachment_id>
    DELETE,PUT      /bins/<bin_id>/items/<item_id>
    POST            /chat
    DELETE          /chat/sessions/<session_id>
    POST            /chat/stream
    PUT             /groups
    POST            /groups/invitations
    DELETE          /groups/invitations/<inv_id>
    DELETE          /groups/members/<user_id>
    PUT             /groups/members/<user_id>/owner
    POST            /groups/members/<user_id>/reset-password
    DELETE,PUT      /holdings/<holding_id>
    POST            /holdings/<holding_id>/move
    DELETE          /items/<item_id>
    POST            /items/<item_id>/attachments
    DELETE,PUT      /items/<item_id>/attachments/<attachment_id>
    POST            /items/<item_id>/checkin
    POST            /items/<item_id>/checkin/undo
    PATCH,POST      /items/<item_id>/checkout
    DELETE,POST     /items/<item_id>/checkout/snooze
    POST            /items/<item_id>/describe
    POST            /items/<item_id>/holdings
    POST            /items/<item_id>/maintenance
    DELETE,PUT      /items/<item_id>/maintenance/<entry_id>
    POST            /items/<item_id>/maintenance/<entry_id>/reopen
    DELETE,POST     /items/<item_id>/maintenance/<entry_id>/snooze
    POST            /items/<item_id>/maintenance/<entry_id>/videos
    DELETE,POST     /items/<item_id>/snooze
    POST            /items/<item_id>/purchase
    POST            /items/<item_id>/videos
    POST            /items/import
    POST            /items/import/preview
    POST            /jobs/<kind>
    POST            /labels
    DELETE,PUT      /labels/<label_id>
    POST            /locations
    DELETE,PUT      /locations/<location_id>
    POST            /migrate/postgres
    POST            /notifiers
    DELETE,PUT      /notifiers/<notifier_id>
    POST            /notifiers/dispatch
    POST            /notifiers/test
    DELETE          /qr-tags/<tag_id>
    POST            /restock/<item_id>/restocked
    PUT             /settings/ai
    PUT             /settings/ai/jobs
    POST            /settings/ai/models
    PUT             /settings/chat
    POST            /stocktakes
    DELETE          /stocktakes/<stocktake_id>
    POST            /stocktakes/<stocktake_id>/apply
    DELETE          /stocktakes/<stocktake_id>/lines/<line_id>
    POST            /suggestions/<sugg_id>/accept
    POST            /suggestions/<sugg_id>/reject
    POST            /tokens
    DELETE          /tokens/<token_id>
    POST            /trash/empty
    DELETE          /trash/<trash_id>
    POST            /trash/<trash_id>/restore
    PUT             /users/change-password
    POST            /users/login
    POST            /users/logout
    POST            /users/register
    DELETE,PUT      /users/self
    POST            /vault/lock
    POST            /vault/passphrase
    POST            /vault/reset
    POST            /vault/unlock
    DELETE          /videos/<attachment_id>
""".strip().splitlines() for m in line.split()[0].split(",") for r in line.split()[1:]}


def test_the_maintenance_actions_leave_a_hidden_item_alone_while_locked(auth_client, app):
    """Their counts said whether a hidden item has a photo or a date with a time in it, and
    what they did to it was a locked write. Each now counts the visible item alone, until
    someone unlocks."""
    ids = {name: _item(auth_client, name, purchaseDate="2024-01-02T11:22:33",
                       warrantyExpires="2025-01-02T11:22:33")["id"] for name in ("Plain", "Secret")}
    for name, item_id in ids.items():
        _upload(auth_client, f"/api/v1/items/{item_id}/attachments", f"{name}.png", _png(), type="photo")
    with app.app_context():
        for a in db.session.query(Attachment):
            a.primary = False
            os.remove(a.document.path + ".thumb.jpg")
        for i in db.session.query(Item):
            i.import_ref = ""
        db.session.commit()
    _hide(app, ids["Secret"])

    def the_secret():
        with app.app_context():
            row = db.session.get(Item, ids["Secret"])
            return (row.purchase_date, row.warranty_expires, row.import_ref,
                    [a.primary for a in row.attachments],
                    [os.path.exists(a.document.path + ".thumb.jpg") for a in row.attachments])

    untouched = the_secret()
    answers = {route: auth_client.post(f"/api/v1/actions/{route}", json={}).get_json()
               for route in ("zero-item-time-fields", "set-primary-photos", "ensure-import-refs",
                             "generate-thumbnails")}

    assert answers == {"zero-item-time-fields": {"completed": 2},     # one item, two dates
                       "set-primary-photos": {"completed": 1},
                       "ensure-import-refs": {"completed": 1},
                       "generate-thumbnails": {"generated": 1, "skipped": 0}}
    assert the_secret() == untouched, "a locked session wrote to a hidden item"

    _unlock(auth_client)
    assert auth_client.post("/api/v1/actions/zero-item-time-fields", json={}).get_json() == {"completed": 2}
    assert auth_client.post("/api/v1/actions/set-primary-photos", json={}).get_json() == {"completed": 1}
    assert auth_client.post("/api/v1/actions/generate-thumbnails", json={}).get_json() == {
        "generated": 1, "skipped": 1}


def test_ensuring_asset_ids_skips_hidden_items_but_not_their_ids(auth_client, app, gid):
    """A hidden item keeps its number, so a visible one mustn't be given it, and one with none
    gets none until someone who can see it asks."""
    with app.app_context():
        db.session.add_all([Item(name="Secret Held", group_id=gid, hidden=True, asset_id=1),
                            Item(name="Secret Bare", group_id=gid, hidden=True),
                            Item(name="Plain", group_id=gid)])
        db.session.commit()

    assert auth_client.post("/api/v1/actions/ensure-asset-ids", json={}).get_json() == {"completed": 1}

    with app.app_context():
        ids = {i.name: i.asset_id for i in db.session.query(Item)}
    assert ids == {"Secret Held": 1, "Secret Bare": 0, "Plain": 2}


def test_every_write_route_says_how_a_hidden_item_can_reach_it(app):
    """Nothing can find a handle in a JSON body by looking, so a new route is refused until
    someone has read it and listed it. Listing it in _BODY_HANDLES is what gets it tried."""
    routes = {f"{m} {rule}" for rule in app.url_map.iter_rules()
              for m in rule.methods - {"GET", "HEAD", "OPTIONS"}}
    declared = _BODY_HANDLES.keys() | _WRITES_WITHOUT_BODY_HANDLES
    assert routes - declared == set(), (
        f"say how a hidden item can reach these: {routes - declared}. If a JSON field can "
        "name one, add the route to _BODY_HANDLES; if none can, to _WRITES_WITHOUT_BODY_HANDLES.")
    assert declared - routes == set(), f"these routes no longer exist: {declared - routes}"


def test_no_write_route_takes_a_hidden_item_in_its_body(auth_client, app):
    """Naming a hidden item answers exactly as naming one that doesn't exist. Once the vault
    is open it answers differently, so the handle really was reaching the row."""
    w = _vault_world(auth_client, app)
    plain = next(i["id"] for i in auth_client.get("/api/v1/items").get_json()["items"]
                 if i["name"] == "Plain Saw")
    absent = str(uuid.uuid4())

    def send(route, handle):
        method, rule = route.split()
        path = rule.replace("<item_id>", plain).replace("<stocktake_id>", w.stocktake)
        return auth_client.open(path, method=method,
                                json=_BODY_HANDLES[route](handle))

    def answer(route, handle):
        r = send(route, handle)
        return r.status_code, r.get_data(as_text=True).replace(handle, "<handle>")

    def handle(route):
        return w.holding if route in _BODY_HANDLE_IS_A_HOLDING else w.secret

    for route in _BODY_HANDLES:
        assert answer(route, handle(route)) == answer(route, absent), route

    # Merging deletes the hidden item, and so comes last in _BODY_HANDLES.
    _unlock(auth_client)
    for route in _BODY_HANDLES:
        missing = send(route, absent).status_code
        reached = send(route, handle(route))
        if route == "POST /api/v1/items/import/undo":  # says how many it moved, not a 404
            assert reached.get_json() == {"moved": 1}, f"{route} never reached the row"
            entry = auth_client.get("/api/v1/trash").get_json()["items"][0]["id"]
            assert auth_client.post(f"/api/v1/trash/{entry}/restore", json={}).status_code == 200
            continue
        assert reached.status_code != missing, f"{route} never reached the row"


# ---- what the sweep found, each under its own name --------------------------
# Reads the sweep can't see the point of (a total, a write) and the same leaks stated
# plainly, so a regression says what broke.

def _secret(c, app, name="Secret Telescope", **kw):
    item = _item(c, name, **kw)
    _hide(app, item["id"])
    return item


def _reset(c):
    """Confirm a reset of what a preview has just counted, as the Items page does. A reset
    is for a passphrase someone forgot, so one is set first if there is none."""
    if not c.get("/api/v1/vault/status").get_json()["configured"]:
        assert _set_phrase(c, "forgotten").status_code == 200
    n = c.post("/api/v1/vault/reset", json={}).get_json()["willDestroy"]
    return c.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": n})


def _unlock(c):
    _set_phrase(c)
    r = c.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    assert r.status_code == 200, r.get_data(as_text=True)


def test_a_hidden_items_files_cannot_be_fetched_by_document_id(auth_client, app):
    """The document route is what every photo and download links to, and it answered
    any id in the household. Knowing the id is not authorisation."""
    item = _item(auth_client, "Secret Telescope")
    box = auth_client.post("/api/v1/bins", json={"name": "Crate"}).get_json()
    owner_path = f"/api/v1/items/{item['id']}/attachments"
    photo = _upload(auth_client, owner_path, "secret-photo.png", _png(), type="photo",
                    name="secret-photo.png")["attachments"][-1]["document"]["id"]
    video = _upload(auth_client, f"/api/v1/items/{item['id']}/videos", "secret-clip.mp4",
                    b"clip")["document"]["id"]
    entry = auth_client.post(f"/api/v1/items/{item['id']}/maintenance",
                             json={"name": "Service"}).get_json()
    how_to = _upload(auth_client, f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/videos",
                     "secret-how.mp4", b"how")["document"]["id"]
    crate = _upload(auth_client, f"/api/v1/bins/{box['id']}/attachments", "crate.png", _png(),
                    type="photo")["attachments"][-1]["document"]["id"]
    _hide(app, item["id"])

    for doc in (photo, video, how_to):
        for suffix in ("", "?thumb=1"):
            r = auth_client.get(f"/api/v1/documents/{doc}{suffix}")
            assert r.status_code == 404, f"{doc}{suffix} was served while locked"
            assert "secret" not in r.get_data(as_text=True)
    assert auth_client.get(f"/api/v1/documents/{crate}").status_code == 200, \
        "a bin's photo went with the hidden item's"

    _unlock(auth_client)
    for doc in (photo, video, how_to):
        assert auth_client.get(f"/api/v1/documents/{doc}").status_code == 200
    assert auth_client.get(f"/api/v1/documents/{photo}?thumb=1").status_code == 200


def test_a_file_whose_item_is_gone_cannot_be_fetched(auth_client, app):
    """Deleting an item leaves its Document behind, and an earlier version's vault reset did
    the same. That would hand the photos back to whoever had the id."""
    item = _item(auth_client, "Secret Telescope")
    doc = _upload(auth_client, f"/api/v1/items/{item['id']}/attachments", "secret.png", _png(),
                  type="photo")["attachments"][-1]["document"]["id"]

    with app.app_context():
        # Deleting an item now removes its Documents too; keep one as an older version's
        # delete or reset left it: a row with no attachment.
        db.session.delete(db.session.get(Document, doc).attachment)
        db.session.commit()
        assert db.session.get(Document, doc) is not None, "nothing left to test"
    assert auth_client.get(f"/api/v1/documents/{doc}").status_code == 404


def test_a_hidden_items_video_cannot_be_played_or_deleted_while_locked(auth_client, app):
    item = _item(auth_client, "Secret Telescope")
    entry = auth_client.post(f"/api/v1/items/{item['id']}/maintenance",
                             json={"name": "Service"}).get_json()
    videos = [_upload(auth_client, f"/api/v1/items/{item['id']}/videos", "a.mp4", b"a")["id"],
              _upload(auth_client, f"/api/v1/items/{item['id']}/maintenance/{entry['id']}/videos",
                      "b.mp4", b"b")["id"]]
    _hide(app, item["id"])

    for vid in videos:
        assert auth_client.get(f"/api/v1/videos/{vid}/stream").status_code == 404
        assert auth_client.delete(f"/api/v1/videos/{vid}").status_code == 404

    _unlock(auth_client)
    for vid in videos:
        assert auth_client.get(f"/api/v1/videos/{vid}/stream").status_code == 200, \
            "the delete went through while locked, or unlocking didn't open it"


def test_a_hidden_items_custom_fields_are_not_offered(auth_client, app):
    """The field-name and value pickers read the fields table directly."""
    _item(auth_client, "Ordinary Telescope",
          fields=[{"name": "Colour", "type": "text", "textValue": "red"}])
    _secret(auth_client, app,
            fields=[{"name": "Vault code", "type": "text", "textValue": "1234"}])

    assert auth_client.get("/api/v1/items/fields").get_json() == ["Colour"]
    assert auth_client.get("/api/v1/items/fields/values").get_json() == ["red"]
    assert auth_client.get("/api/v1/items/fields/values?field=Vault code").get_json() == []

    _unlock(auth_client)
    assert auth_client.get("/api/v1/items/fields").get_json() == ["Colour", "Vault code"]
    assert auth_client.get("/api/v1/items/fields/values").get_json() == ["1234", "red"]


def test_a_visible_item_does_not_name_a_hidden_relative(auth_client, app):
    parent = _item(auth_client, "Cabinet")
    secret = _item(auth_client, "Secret Telescope", parentId=parent["id"])
    child = _item(auth_client, "Eyepiece", parentId=secret["id"])
    sibling = _item(auth_client, "Shelf", parentId=parent["id"])
    _hide(app, secret["id"])

    above = auth_client.get(f"/api/v1/items/{parent['id']}").get_json()
    below = auth_client.get(f"/api/v1/items/{child['id']}").get_json()

    assert [c["id"] for c in above["children"]] == [sibling["id"]]
    assert below["parent"] is None
    assert "Secret Telescope" not in str(above) + str(below)

    _unlock(auth_client)
    assert sorted(c["id"] for c in auth_client.get(
        f"/api/v1/items/{parent['id']}").get_json()["children"]) == sorted(
            [secret["id"], sibling["id"]])
    assert auth_client.get(f"/api/v1/items/{child['id']}").get_json()["parent"]["id"] == secret["id"]


def test_a_hidden_item_cannot_be_made_a_parent_while_locked(auth_client, app):
    """Accepting it would confirm the item exists, and the response echoed its summary."""
    plain = _item(auth_client, "Eyepiece")
    secret = _secret(auth_client, app)

    for r in (auth_client.patch(f"/api/v1/items/{plain['id']}", json={"parentId": secret["id"]}),
              auth_client.put(f"/api/v1/items/{plain['id']}", json={"parentId": secret["id"]}),
              auth_client.post("/api/v1/items", json={"name": "New", "parentId": secret["id"]})):
        assert r.status_code == 404, r.get_data(as_text=True)
        assert "Secret Telescope" not in r.get_data(as_text=True)

    _unlock(auth_client)
    r = auth_client.patch(f"/api/v1/items/{plain['id']}", json={"parentId": secret["id"]})
    assert r.status_code == 200 and r.get_json()["parent"]["name"] == "Secret Telescope"


def test_a_place_does_not_count_or_value_what_is_hidden_in_it(auth_client, app):
    """A count reveals that something is there, and a total reveals its price."""
    loc = auth_client.post("/api/v1/locations", json={"name": "Shed"}).get_json()
    box = auth_client.post("/api/v1/bins", json={"name": "Crate", "locationId": loc["id"]}).get_json()
    label = auth_client.post("/api/v1/labels", json={"name": "Optics"}).get_json()
    place = {"binId": box["id"], "labelIds": [label["id"]]}
    _item(auth_client, "Ordinary Telescope", purchasePrice="10.00", **place)
    _secret(auth_client, app, purchasePrice="999.00", **place)

    def counts():
        found = auth_client.get("/api/v1/search?q=Crate").get_json()["results"]
        shed = auth_client.get("/api/v1/search?q=Shed").get_json()["results"]
        listed = {b["id"]: b for b in auth_client.get("/api/v1/bins").get_json()}
        stats = "/api/v1/groups/statistics"
        return (next(r["count"] for r in found if r["type"] == "bin"),
                next(r["count"] for r in shed if r["type"] == "location"),
                listed[box["id"]]["itemCount"],
                auth_client.get(f"{stats}/labels").get_json()[0]["total"],
                auth_client.get(f"{stats}/locations").get_json()[0]["total"])

    assert counts() == (1, 1, 1, 10.0, 10.0)

    _unlock(auth_client)
    assert counts() == (2, 2, 2, 1009.0, 1009.0)


def test_a_suggestion_about_a_hidden_item_stays_out_of_the_review_queue(auth_client, app, gid):
    """The queue names its items, a cluster's label and rationale were written about
    them, and accepting one would label an item this session may not see."""
    plain = _item(auth_client, "Ordinary Telescope")
    other = _item(auth_client, "Ordinary Mount")
    secret = _item(auth_client, "Secret Telescope")
    with app.app_context():
        rows = {
            "about the secret": AiSuggestion(kind="categorize", label="Optics", group_id=gid,
                                             item_id=secret["id"], rationale="Secret Telescope"),
            "a cluster with it": AiSuggestion(kind="cluster", label="Secret gear", group_id=gid,
                                              payload=json.dumps({"itemIds": [secret["id"], plain["id"]]})),
            "about a plain item": AiSuggestion(kind="categorize", label="Optics", group_id=gid,
                                               item_id=plain["id"]),
            "a plain cluster": AiSuggestion(kind="cluster", label="Stargazing", group_id=gid,
                                            payload=json.dumps({"itemIds": [plain["id"], other["id"]]})),
        }
        db.session.add_all(rows.values())
        db.session.commit()
        ids = {k: v.id for k, v in rows.items()}
    _hide(app, secret["id"])

    r = auth_client.get("/api/v1/suggestions")

    assert sorted(s["id"] for s in r.get_json()["items"]) == sorted(
        [ids["about a plain item"], ids["a plain cluster"]])
    assert "Secret" not in r.get_data(as_text=True)
    for hidden_row in ("about the secret", "a cluster with it"):
        for verb in ("accept", "reject"):
            assert auth_client.post(
                f"/api/v1/suggestions/{ids[hidden_row]}/{verb}").status_code == 404
    with app.app_context():
        assert db.session.get(Item, secret["id"]).labels == [], "a locked accept labelled it"
        assert db.session.get(AiSuggestion, ids["a cluster with it"]).status == "pending"
    assert auth_client.post(
        f"/api/v1/suggestions/{ids['about a plain item']}/accept").status_code == 200

    _unlock(auth_client)
    assert ids["a cluster with it"] in {
        s["id"] for s in auth_client.get("/api/v1/suggestions").get_json()["items"]}
    r = auth_client.post(f"/api/v1/suggestions/{ids['about the secret']}/accept")
    assert r.status_code == 200


def test_deleting_a_place_while_locked_keeps_where_a_hidden_item_was(auth_client, app):
    """The place reads as empty to a locked session, and goes. Its placements go with it, as
    anyone's do, but nobody deleting it could have known about this one, so it says where it
    was, for whoever unlocks. A visible item's was in the count they were shown."""
    house = auth_client.post("/api/v1/locations", json={"name": "House"}).get_json()
    room = auth_client.post("/api/v1/locations", json={"name": "Safe Room",
                                                       "parentId": house["id"]}).get_json()
    closet = auth_client.post("/api/v1/locations", json={"name": "Closet",
                                                         "parentId": room["id"]}).get_json()
    box = auth_client.post("/api/v1/bins", json={"name": "Strongbox", "locationId": room["id"]}).get_json()
    in_bin = _item(auth_client, "Secret Ring", binId=box["id"], notes="Grandma's")
    in_closet = _item(auth_client, "Secret Coat", locationId=closet["id"])
    plain = _item(auth_client, "Plain Coat", locationId=closet["id"])
    _hide(app, in_bin["id"])
    _hide(app, in_closet["id"])

    assert auth_client.get(f"/api/v1/locations/{room['id']}").get_json()["itemCount"] == 0
    assert auth_client.delete(f"/api/v1/locations/{room['id']}").status_code == 204

    assert auth_client.get(f"/api/v1/items/{plain['id']}").get_json()["notes"] == ""
    _unlock(auth_client)
    ring = auth_client.get(f"/api/v1/items/{in_bin['id']}").get_json()
    coat = auth_client.get(f"/api/v1/items/{in_closet['id']}").get_json()
    assert ring["location"] is None and ring["notes"].startswith("Grandma's\n")
    assert "House › Safe Room › Strongbox" in ring["notes"]
    assert "House › Safe Room › Closet" in coat["notes"]


def test_deleting_a_bin_while_locked_keeps_where_a_hidden_item_was(auth_client, app):
    """The item keeps the bin's location, as anyone's does, but not the bin, and the bin
    read as empty to whoever deleted it. DOCS says a place it was in is noted."""
    shed = auth_client.post("/api/v1/locations", json={"name": "Shed"}).get_json()
    box = auth_client.post("/api/v1/bins", json={"name": "Lockbox", "locationId": shed["id"]}).get_json()
    ring = _item(auth_client, "Secret Ring", binId=box["id"], notes="Grandma's")
    plain = _item(auth_client, "Plain Saw", binId=box["id"])
    _hide(app, ring["id"])

    assert auth_client.delete(f"/api/v1/bins/{box['id']}").status_code == 204

    assert auth_client.get(f"/api/v1/items/{plain['id']}").get_json()["notes"] == ""
    _unlock(auth_client)
    ring = auth_client.get(f"/api/v1/items/{ring['id']}").get_json()
    assert ring["bin"] is None and ring["location"]["name"] == "Shed"
    assert ring["notes"] == "Grandma's\nWas in Shed › Lockbox until that was deleted."


def test_deleting_a_place_while_unlocked_leaves_the_notes_alone(auth_client, app):
    """They saw it in the count, and said yes."""
    room = auth_client.post("/api/v1/locations", json={"name": "Safe Room"}).get_json()
    secret = _secret(auth_client, app, locationId=room["id"])
    _unlock(auth_client)

    assert auth_client.delete(f"/api/v1/locations/{room['id']}").status_code == 204

    assert auth_client.get(f"/api/v1/items/{secret['id']}").get_json()["notes"] == ""


def test_deleting_a_hidden_item_takes_the_clusters_written_about_it(auth_client, app, gid):
    """A cluster's label and rationale were written about all its members. With this one gone
    nothing marks the suggestion as about a hidden item, and locked members could read it."""
    plain = _item(auth_client, "Plain Saw")
    secret = _secret(auth_client, app)
    with app.app_context():
        cluster = AiSuggestion(kind="cluster", label="Secret Telescope and friends", group_id=gid,
                               payload=json.dumps({"itemIds": [plain["id"], secret["id"]]}))
        db.session.add(cluster)
        db.session.commit()
        cluster_id = cluster.id
    _unlock(auth_client)

    assert auth_client.delete(f"/api/v1/items/{secret['id']}").status_code == 204

    with app.app_context():
        assert db.session.get(AiSuggestion, cluster_id) is None


def test_a_hidden_item_cannot_be_taken_out_of_a_bin_while_locked(auth_client, app):
    """The 204 said "yes, that item is in this bin", and moved it."""
    box = auth_client.post("/api/v1/bins", json={"name": "Crate"}).get_json()
    secret = _secret(auth_client, app, binId=box["id"])

    r = auth_client.delete(f"/api/v1/bins/{box['id']}/items/{secret['id']}")

    assert r.status_code == 404
    with app.app_context():
        assert db.session.get(Item, secret["id"]).bin_id == box["id"]


def test_a_hidden_item_cannot_be_merged_while_locked(auth_client, app):
    """A merge deletes its source and moves everything it owns into a visible item."""
    keep = _item(auth_client, "Ordinary Telescope")
    source = _secret(auth_client, app)

    r = auth_client.post(f"/api/v1/items/{keep['id']}/merge", json={"sourceId": source["id"]})

    assert r.status_code == 404
    assert "Secret Telescope" not in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Item, source["id"]) is not None, "merged while locked"


def test_undoing_a_merge_into_a_hidden_item_answers_as_if_it_had_gone(auth_client, app):
    """The id travels in the payload, so the sweep of the URL map can't try it."""
    keep = _secret(auth_client, app)
    payload = {"source": {"name": "Copy"}, "moved": {}}

    hidden = auth_client.post("/api/v1/items/undo-merge", json={"keepId": keep["id"], **payload})
    absent = auth_client.post("/api/v1/items/undo-merge", json={"keepId": "no-such-id", **payload})

    assert (hidden.status_code, hidden.get_json()) == (absent.status_code, absent.get_json())
    assert hidden.status_code == 404
    assert "Copy" not in auth_client.get("/api/v1/items").get_data(as_text=True)


def test_undoing_a_merge_keeps_a_hidden_item_hidden(auth_client, app):
    """The recreated item came back in plain view, to every locked session."""
    keep = _secret(auth_client, app, "Secret Telescope")
    source = _secret(auth_client, app, "Secret Telescope copy")
    _unlock(auth_client)
    merged = auth_client.post(f"/api/v1/items/{keep['id']}/merge",
                              json={"sourceId": source["id"]})
    assert merged.status_code == 200, merged.get_data(as_text=True)

    undone = auth_client.post("/api/v1/items/undo-merge", json=merged.get_json()["undo"])
    assert undone.status_code == 201, undone.get_data(as_text=True)

    auth_client.post("/api/v1/vault/lock")
    assert "Secret Telescope copy" not in auth_client.get("/api/v1/items").get_data(as_text=True)


def test_items_hidden_before_any_passphrase_cannot_be_merged(auth_client, app):
    """So a merge that nothing can undo is never made: they read as absent until an
    owner sets a passphrase and unlocks, and then the undo has one."""
    keep, source = (_secret(auth_client, app, n) for n in ("Telescope", "Telescope copy"))
    assert auth_client.post(f"/api/v1/items/{keep['id']}/merge",
                            json={"sourceId": source["id"]}).status_code == 404


def test_undoing_a_hidden_merge_after_a_reset_waits_for_a_passphrase(auth_client, app):
    """The keeper was unhidden, then the vault was reset. The hidden copy must not come
    back in plain view, or hidden for good: refused, and it works after the step it names."""
    keep, source = (_secret(auth_client, app, n) for n in ("Telescope", "Telescope copy"))
    _unlock(auth_client)
    undo = auth_client.post(f"/api/v1/items/{keep['id']}/merge",
                            json={"sourceId": source["id"]}).get_json()["undo"]
    assert auth_client.patch(f"/api/v1/items/{keep['id']}",
                             json={"hidden": False}).status_code == 200
    assert _reset(auth_client).status_code == 200

    refused = auth_client.post("/api/v1/items/undo-merge", json=undo)
    assert refused.status_code == 409
    assert "Set vault passphrase" in refused.get_json()["error"]
    assert "Then undo the merge again" in refused.get_json()["error"]
    assert "Telescope copy" not in auth_client.get("/api/v1/items").get_data(as_text=True)

    _set_phrase(auth_client)
    assert auth_client.post("/api/v1/items/undo-merge", json=undo).status_code == 201


def test_a_hidden_item_cannot_be_merged_into_a_visible_one(auth_client, app):
    """The visible keeper would carry the hidden item's notes and history into plain
    view for every locked session. Refused like the chat preview; nothing moves."""
    keep = _item(auth_client, "Telescope")
    source = _secret(auth_client, app, "Telescope", notes="the combination is 1234")
    _unlock(auth_client)

    r = auth_client.post(f"/api/v1/items/{keep['id']}/merge", json={"sourceId": source["id"]})

    assert r.status_code == 409
    assert "hide the item to keep first" in r.get_json()["error"]
    with app.app_context():
        assert db.session.get(Item, source["id"]) is not None
        kept = db.session.get(Item, keep["id"])
        assert kept.hidden is False and not kept.notes


def test_a_visible_item_can_still_be_merged_into_a_hidden_one(auth_client, app):
    keep = _secret(auth_client, app, "Telescope")
    source = _item(auth_client, "Telescope")
    _unlock(auth_client)
    r = auth_client.post(f"/api/v1/items/{keep['id']}/merge", json={"sourceId": source["id"]})
    assert r.status_code == 200, r.get_data(as_text=True)
    undone = auth_client.post("/api/v1/items/undo-merge", json=r.get_json()["undo"])
    assert undone.status_code == 201
    with app.app_context():  # each side keeps its own state
        assert db.session.get(Item, keep["id"]).hidden is True
        assert db.session.get(Item, undone.get_json()["id"]).hidden is False


def test_background_enrichment_never_sends_a_hidden_item_out(auth_client, app, gid, monkeypatch):
    """Its names go to a web search and the AI provider, and the job looked at everything."""
    from app.services import jobs
    _item(auth_client, "Ordinary Telescope")
    _secret(auth_client, app)
    sent = []
    monkeypatch.setattr("app.services.enrich.enabled", lambda: True)
    monkeypatch.setattr("app.services.enrich.describe", lambda fields, **_: (
        sent.append(fields["name"]) or {"description": "A telescope.", "keywords": []}))

    with app.app_context():
        jobs.run_job(jobs.enqueue("enrich", gid))
        job = db.session.query(Job).filter_by(kind="enrich").one()
        assert job.status == "done", job.error
        result = json.loads(job.result)

    assert sent == ["Ordinary Telescope"]
    assert result["remaining"] == 0, "the hidden item is counted as still to do"


@pytest.mark.parametrize("kind", ["categorize", "cluster"])
def test_background_tooling_never_sends_a_hidden_item_out(kind, auth_client, app, gid, monkeypatch):
    from app.services import jobs
    _item(auth_client, "Ordinary Telescope")
    _secret(auth_client, app)
    prompts = []

    class _Provider:
        def complete_json(self, prompt, max_tokens=None):
            prompts.append(prompt)
            return {"label": "Optics", "confidence": 0.1, "clusters": []}

    monkeypatch.setattr("app.services.tooling._job_provider", lambda opts: _Provider())

    with app.app_context():
        jobs.run_job(jobs.enqueue(kind, gid))
        job = db.session.query(Job).filter_by(kind=kind).one()
        assert job.status == "done", job.error

    assert prompts and all("Secret Telescope" not in p for p in prompts)
    assert any("Ordinary Telescope" in p for p in prompts)


def test_every_background_job_kind_has_a_test_above(app):
    """A job runs with no session to have unlocked anything, and each kind sends names
    somewhere of its own. A new one needs a test of what it sends."""
    from app.services import jobs
    assert set(jobs.known_kinds()) == {"enrich", "categorize", "cluster"}


def test_review_decisions_about_a_hidden_item_are_not_fed_to_the_provider(auth_client, app, gid):
    """Accepted suggestions are few-shot examples in later prompts, named by item."""
    from app.models import utcnow
    from app.services.tooling import icl_examples
    plain = _item(auth_client, "Ordinary Telescope")
    secret = _item(auth_client, "Secret Telescope")
    with app.app_context():
        db.session.add_all([
            AiSuggestion(kind="categorize", status="accepted", label="Optics", group_id=gid,
                         item_id=i["id"], resolved_at=utcnow()) for i in (plain, secret)])
        db.session.commit()
    _hide(app, secret["id"])

    with app.app_context():
        examples = icl_examples(gid, "categorize")

    assert "Ordinary Telescope" in examples
    assert "Secret Telescope" not in examples


def test_no_agent_tool_reveals_a_hidden_item_while_locked(auth_client, app, gid):
    """Every tool the model has, called with the hidden item's id, name and marker. A
    new tool is covered by default."""
    from app.services.ai.agent import TOOLS
    w = _vault_world(auth_client, app)

    called = set()
    with app.app_context():
        for tool in TOOLS:
            params = tool["parameters"]["properties"]
            for value in (w.secret, f"{MARK} Telescope", MARK):
                args = {p: (True if spec["type"] == "boolean" else value)
                        for p, spec in params.items()}
                out = json.dumps(_tool(gid, tool["name"], **args))
                called.add(tool["name"])
                assert MARK not in out, f"{tool['name']}({value}) leaked: {out}"
                assert w.secret not in out, f"{tool['name']}({value}) leaked its id: {out}"
        assert db.session.get(Item, w.secret).hidden is True
    assert {"search_items", "get_item", "where_is", "list_restock", "list_checkouts",
            "list_hidden", "merge_duplicate_items", "check_in_item", "hide_item"} <= called


def test_agent_merge_candidates_do_not_name_a_hidden_item(auth_client, app, gid):
    """Two visible matches make the name ambiguous, so the tool lists candidates."""
    _item(auth_client, "Ordinary Telescope")
    _item(auth_client, "Other Telescope")
    _secret(auth_client, app)

    with app.app_context():
        out = _tool(gid, "merge_duplicate_items",
                    keep_name_or_id="Telescope", source_name_or_id="Telescope")

    assert sorted(c["name"] for c in out["candidates"]) == ["Ordinary Telescope", "Other Telescope"]


@pytest.mark.parametrize("tool, args", [
    ("hide_item", {"name_or_id": "Plain Ring"}),
    ("where_is", {"name_or_id": "Plain Ring"}),
    ("get_item", {"name_or_id": "Plain Ring"}),
    ("add_label_to_item", {"item": "Plain Ring", "label": "Jewelry"}),
    ("check_out_item", {"name_or_id": "Plain Ring"}),
    ("check_in_item", {"name_or_id": "Plain Ring"}),
    ("merge_duplicate_items", {"keep_name_or_id": "Plain Ring",
                               "source_name_or_id": "Other Ring"}),
    ("merge_duplicate_items", {"keep_name_or_id": "Plain Ring",
                               "source_name_or_id": "Other Ring", "confirm": True}),
])
def test_every_tool_says_which_item_it_means_by_id(tool, args, auth_client, app, gid):
    """A chat keeps the result, and an item is often renamed before it is hidden. The name in
    the result then ties the turn to nothing, and the old name and place read to anyone."""
    plain = _item(auth_client, "Plain Ring")
    _item(auth_client, "Other Ring")
    auth_client.post("/api/v1/labels", json={"name": "Jewelry"})

    with app.app_context():
        if tool == "check_in_item":
            _tool(gid, "check_out_item", name_or_id="Plain Ring")
        out = _tool(gid, tool, **args)

    assert plain["id"] in json.dumps(out), out


# ---- chat history ------------------------------------------------------------

class _Scripted:
    """Plays each model turn from a script: a tuple is a tool call, a string the reply.
    Records what the model was shown, on both the plain and the streaming path."""
    name = "fake"

    def __init__(self, *turns):
        self.turns = list(turns)
        self.seen = []

    def available(self):
        return True

    def _next(self, messages):
        self.seen.append(json.dumps(messages))
        turn = self.turns.pop(0)
        if isinstance(turn, tuple):
            return ChatResult(tool_calls=[ToolCall(id="1", name=turn[0], arguments=turn[1])])
        return ChatResult(content=turn)

    def chat(self, messages, system="", tools=None, max_tokens=2048):
        return self._next(messages)

    def chat_stream(self, messages, system="", tools=None, max_tokens=2048):
        yield {"type": "final", "result": self._next(messages)}


def _say(c, path, message, session_id=None):
    r = c.post(f"/api/v1{path}", json={"message": message, "sessionId": session_id})
    assert r.status_code == 200, r.get_data(as_text=True)
    if path == "/chat":
        return r.get_json()["sessionId"]
    last = json.loads(r.get_data(as_text=True).splitlines()[-1])
    assert last["type"] == "done", last
    return last["sessionId"]


def _member(auth_client, app):
    """A second person in the household, locked, with no passphrase. They can't open
    another member's chat (HH-09): for a locked reader of the SAME chat, see
    `_elsewhere`."""
    invite = auth_client.post("/api/v1/groups/invitations", json={"uses": 1}).get_json()["token"]
    c = app.test_client()
    r = c.post("/api/v1/users/register", json={"email": "m@m.com", "password": "password",
                                               "name": "M", "token": invite})
    assert r.status_code == 201, r.get_data(as_text=True)
    c.environ_base["HTTP_AUTHORIZATION"] = c.post(
        "/api/v1/users/login", json={"username": "m@m.com", "password": "password"}).get_json()["token"]
    return c


def _elsewhere(auth_client, app):
    """The same person signed in on another device: a separate credential, so locked
    while the first is open (an unlock is per credential). Since chats became their
    starter's alone (HH-09), this is the locked reader a chat can have — the tests below
    used a second member for that until then."""
    import time
    c = app.test_client()
    for _ in range(20):  # a JWT minted in the same second as the first one is that one
        token = c.post("/api/v1/users/login",
                       json={"username": "t@t.com", "password": "password"}).get_json()["token"]
        if token != auth_client.environ_base["HTTP_AUTHORIZATION"]:
            break
        time.sleep(0.1)
    assert token != auth_client.environ_base["HTTP_AUTHORIZATION"]
    c.environ_base["HTTP_AUTHORIZATION"] = token
    return c


def _stored_lines(app, sid):
    with app.app_context():
        session = db.session.get(ChatSession, sid)
        return session.title, [(m.content, m.tool_trace) for m in session.messages]


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_chat_history_withholds_what_a_locked_session_may_not_read(path, auth_client, app, monkeypatch):
    """A transcript keeps what the assistant said with the vault open, and any member can
    open any of the household's chats. Reply-only turns count: "it's behind the panel"
    names nothing, and came from the vault all the same."""
    secret = _secret(auth_client, app, description="behind the panel")
    _unlock(auth_client)
    script = _Scripted(("list_hidden", {}), "You have a Secret Telescope.",
                       "It's behind the panel.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, path, "what's in the vault?")
    _say(auth_client, path, "and where is that?", sid)
    machine = app.test_client()
    machine.environ_base["HTTP_AUTHORIZATION"] = "Bearer " + auth_client.post(
        "/api/v1/tokens", json={"name": "bot"}).get_json()["token"]

    def read(c):
        session = c.get(f"/api/v1/chat/sessions/{sid}").get_json()
        listed = c.get("/api/v1/chat/sessions").get_json()["items"]
        return session, listed, json.dumps([session, listed])

    # Another credential, while this one is still open: an unlock is one session's.
    session, listed, text = read(machine)
    assert [m["content"] for m in session["messages"]] == [vault.WITHHELD] * 4
    assert [m["toolTrace"] for m in session["messages"]] == [[]] * 4
    assert session["title"] == listed[0]["title"] == vault.WITHHELD
    for bit in ("Secret Telescope", "panel", "the vault?", "where is that", secret["id"]):
        assert bit not in text, f"a locked session read {bit!r} in the chat history"

    # The same credential once it locks.
    auth_client.post("/api/v1/vault/lock")
    assert "Secret Telescope" not in read(auth_client)[2]
    assert "panel" not in read(auth_client)[2]

    # Nothing was lost: unlocking brings it back, and the bookkeeping stays out of the API.
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    session, listed, text = read(auth_client)
    assert [m["content"] for m in session["messages"]] == [
        "what's in the vault?", "You have a Secret Telescope.",
        "and where is that?", "It's behind the panel."]
    assert session["messages"][1]["toolTrace"][0]["tool"] == "list_hidden"
    assert vault.OPEN_VAULT_TURN["tool"] not in text


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_a_chat_about_an_item_is_withheld_once_it_is_hidden_and_the_rest_stays(
        path, auth_client, app, monkeypatch):
    """An earlier conversation about the item never saw an open vault. Only its turn
    goes: the question ("the telescope?") too, though it lacks the item's full name."""
    secret = _item(auth_client, "Secret Telescope")
    _item(auth_client, "Ordinary Hammer")
    script = _Scripted("It's in the shed.",
                       ("search_items", {"query": "Telescope"}), "That's in the attic.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, path, "where is my hammer?")
    _say(auth_client, path, "and the telescope?", sid)
    _hide(app, secret["id"])

    session = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()

    assert [m["content"] for m in session["messages"]] == [
        "where is my hammer?", "It's in the shed.", *[vault.WITHHELD] * 2]
    assert session["title"] == "where is my hammer?"


def _old_chat(app, gid, *turns, title="hello"):
    """A chat from before turns were stamped. Each turn is (question, answer, its trace)."""
    with app.app_context():
        session = ChatSession(title=title, group_id=gid)
        db.session.add(session)
        db.session.flush()
        for i, (question, answer, trace) in enumerate(turns):
            db.session.add_all([
                ChatMessage(role="user", content=question, position=2 * i, session_id=session.id),
                ChatMessage(role="assistant", content=answer, position=2 * i + 1,
                            session_id=session.id, tool_trace=json.dumps(trace) if trace else "")])
        db.session.commit()
        return session.id


def _age(app, item, days=1):
    """So a chat saved after it was made in this test isn't what's newer."""
    with app.app_context():
        row = db.session.get(Item, item["id"])
        row.created_at = row.created_at - timedelta(days=days)
        db.session.commit()


def test_a_chat_from_before_stamps_is_withheld_whole_while_anything_is_hidden(auth_client, app, gid):
    """It can't say whether it ran with the vault open, and nothing in it need name what it
    is about: "it's behind the panel", or the name the item had before it was renamed. So it
    all waits for an unlock, and as its words decide nothing, nothing in it is confirmed."""
    sid = _old_chat(app, gid, ("hello", "hi", None),
                    ("where's the old spyglass?", "It's behind the panel.",
                     [{"tool": "where_is", "args": {}, "result": {"name": "Old Spyglass"}}]))
    guessed = _old_chat(app, gid, ("do we own a Secret Telescope?", "No.", None), title="do we own")
    other = _old_chat(app, gid, ("my grocery list please", "Eggs.", None), title="my grocery")
    for chat, title in ((sid, "hello"), (guessed, "do we own"), (other, "my grocery")):
        assert auth_client.get(f"/api/v1/chat/sessions/{chat}").get_json()["title"] == title, \
            "with nothing hidden there is nothing to withhold"

    _secret(auth_client, app)     # made after them all, and named by just one

    for chat in (sid, guessed, other):
        session = auth_client.get(f"/api/v1/chat/sessions/{chat}").get_json()
        assert {m["content"] for m in session["messages"]} == {vault.WITHHELD}
        assert session["title"] == vault.WITHHELD
        assert {m["toolTrace"] == [] for m in session["messages"]} == {True}
    assert {s["title"] for s in auth_client.get("/api/v1/chat/sessions").get_json()["items"]} == {
        vault.WITHHELD}

    _unlock(auth_client)
    lines = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()["messages"]
    assert [m["content"] for m in lines] == ["hello", "hi", "where's the old spyglass?",
                                             "It's behind the panel."], "nothing was lost"


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_a_chat_is_known_by_the_id_after_the_item_is_renamed(path, auth_client, app, monkeypatch):
    """Renaming something before hiding it is what a careful person does. The turn keeps the
    old name, so only the id in the tool's result still ties it to the item."""
    bank = auth_client.post("/api/v1/locations", json={"name": "Bank box 12"}).get_json()
    ring = _item(auth_client, "Engagement Ring", locationId=bank["id"])
    member = _member(auth_client, app)
    script = _Scripted(("where_is", {"name_or_id": "Engagement Ring"}),
                       "The Engagement Ring is in Bank box 12.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, path, "where's the ring?")

    _set_phrase(auth_client)
    assert auth_client.patch(f"/api/v1/items/{ring['id']}",
                             json={"name": "Item 7", "hidden": True}).status_code == 200

    for c in (auth_client, member):
        body = c.get(f"/api/v1/chat/sessions/{sid}").get_data(as_text=True)
        assert "Ring" not in body and "ring" not in body and "Bank box" not in body, body
    assert _reset(auth_client).status_code == 200
    assert "Ring" not in json.dumps(_stored_lines(app, sid)), "the reset left it in the database"


def test_a_chat_titled_after_a_hidden_item_is_not_listed_under_that_title(auth_client, app, gid):
    """A title is the first question, kept even when no message of the turn was."""
    _secret(auth_client, app)
    with app.app_context():
        db.session.add(ChatSession(title="hide the Secret Telescope", group_id=gid))
        db.session.commit()

    assert auth_client.get("/api/v1/chat/sessions").get_json()["items"][0]["title"] == vault.WITHHELD

    _unlock(auth_client)
    assert auth_client.get("/api/v1/chat/sessions").get_json()["items"][0]["title"] == \
        "hide the Secret Telescope"


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_the_model_cannot_be_asked_what_a_locked_session_may_not_read(
        path, auth_client, app, monkeypatch):
    """History is sent back to the provider every turn, so without this a locked session
    just asks the assistant to repeat what the transcript said."""
    _secret(auth_client, app)
    _unlock(auth_client)
    script = _Scripted(("list_hidden", {}), "You have a Secret Telescope.", "I can't see that.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, path, "what's in the vault?")
    auth_client.post("/api/v1/vault/lock")

    _say(auth_client, path, "what did you just tell me?", sid)

    assert "Secret Telescope" not in script.seen[-1]
    assert vault.WITHHELD in script.seen[-1]


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
@pytest.mark.parametrize("start_open", [True, False])
def test_a_turn_counts_as_open_if_the_vault_was_open_at_either_end(
        start_open, path, auth_client, app, gid, monkeypatch):
    """A tool can lock or open it midway, so the state when the turn is saved is only
    half of it."""
    _secret(auth_client, app)
    _set_phrase(auth_client)
    if start_open:
        auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    class _Midway(_Scripted):
        def _next(self, messages):
            group = vault.group_for(gid)
            if start_open:
                vault.lock(group)
            else:
                vault.unlock(group, None, "open sesame")
            return super()._next(messages)

    script = _Midway("It's behind the panel.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, path, "and where is that?")
    auth_client.post("/api/v1/vault/lock")

    assert "panel" not in auth_client.get(f"/api/v1/chat/sessions/{sid}").get_data(as_text=True)


def test_a_passphrase_given_to_the_assistant_is_not_readable_while_locked(
        auth_client, app, monkeypatch):
    """The model hands it to the tool and the trace keeps it: a near miss would tell any
    member almost all of the phrase."""
    _secret(auth_client, app)
    _set_phrase(auth_client, "open sesame")
    script = _Scripted(("unhide_items", {"phrase": "open sesam"}), "That's not it.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", "the phrase is open sesam")

    body = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_data(as_text=True)

    assert "sesam" not in body, "a passphrase attempt is readable in the chat history"


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
@pytest.mark.parametrize("typed, handed", [
    ("unhide it, the phrase is open sesame", "open sesame"),
    ("unhide it, the phrase is OPEN SESAME", "open sesame"),     # the model tidies it up
    ("unhide it, the phrase is open   sesame", "open sesame"),
    ("the phrase is open sesam", "open sesam"),                  # a near miss is nearly the phrase
    ("please unhide everything in the vault for me, the phrase is open sesame", "open sesame"),
])
def test_a_passphrase_given_to_the_assistant_is_not_kept(typed, handed, path, auth_client, app,
                                                         gid, monkeypatch):
    """The database goes further than the API does: a backup is a file that travels, and a
    phrase from it opens whatever is hidden next. It
    goes back to the provider with every later turn, too. It isn't kept anywhere, then."""
    _set_phrase(auth_client, "open sesame")
    script = _Scripted(("unhide_items", {"phrase": handed}), "Done with open sesame.", "Hello.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, path, typed)
    _say(auth_client, path, "thanks", sid)

    title, lines = _stored_lines(app, sid)
    assert "sesam" not in json.dumps([title, lines]).lower()
    assert "[vault passphrase]" in lines[0][0]
    assert "[vault passphrase]" in lines[1][1], "the trace should say a phrase was tried"
    assert title == lines[0][0][:60], "a title only stands while its first line vouches for it"
    assert "sesam" not in script.seen[-1].lower(), "the next turn sent it back to the provider"

    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    r = auth_client.get("/api/v1/backup")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert b"sesam" not in zipfile.ZipFile(io.BytesIO(r.get_data())).read("homehoard.db").lower()


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_a_passphrase_in_a_chats_first_message_is_not_readable_by_a_member(
        path, auth_client, app, monkeypatch):
    """Its title is that message. A member who posts into the chat can't bring it back, and
    the phrase would hand over the vault."""
    secret = _secret(auth_client, app)
    _set_phrase(auth_client, "open sesame")
    member = _elsewhere(auth_client, app)  # a locked reader of this chat (HH-09)
    script = _Scripted(("unhide_items", {"phrase": "open sesame"}), "Unlocked.", "Hi.", "Hi.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, path, "unhide it, the phrase is open sesame")
    assert auth_client.get("/api/v1/vault/status").get_json()["locked"] is False
    auth_client.post("/api/v1/vault/lock")

    for _ in range(2):      # before anyone posts into it, and after
        listed = member.get("/api/v1/chat/sessions").get_json()["items"]
        body = member.get(f"/api/v1/chat/sessions/{sid}").get_data(as_text=True)
        assert [s["title"] for s in listed] == [vault.WITHHELD]
        assert "sesame" not in json.dumps(listed) + body
        _say(member, path, "hello", sid)

    assert "sesame" not in "".join(str(m) for m in script.seen[2:]), "the model was shown it"
    assert member.get(f"/api/v1/items/{secret['id']}").status_code == 404


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
@pytest.mark.parametrize("call, locked_after", [
    (("hide_item", {"name_or_id": "Secret Telescope"}), True),
    (("unhide_items", {"phrase": "open sesame"}), False),
    (("lock_items", {}), True),
])
def test_a_vault_tool_leaves_the_turn_to_finish(call, locked_after, path, auth_client, app, gid,
                                                monkeypatch):
    """These committed inside the turn's savepoint: the write landed, then the turn failed
    with a 500, leaving the session's title and none of its lines."""
    item = _item(auth_client, "Secret Telescope")
    _set_phrase(auth_client, "open sesame")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: _Scripted(call, "Done."))

    sid = _say(auth_client, path, "do it")

    _, lines = _stored_lines(app, sid)
    assert [content for content, _ in lines] == ["do it", "Done."]
    assert auth_client.get("/api/v1/vault/status").get_json()["locked"] is locked_after
    with app.app_context():
        assert db.session.get(Item, item["id"]).hidden is (call[0] == "hide_item")


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_a_failed_turn_leaves_nothing_behind(path, auth_client, app, gid, monkeypatch):
    """Not its title, which held whatever the question said, and not its tools' writes."""
    item = _item(auth_client, "Secret Telescope")
    _set_phrase(auth_client, "open sesame")

    class _FailsNext(_Scripted):
        def _next(self, messages):
            if not self.turns:
                raise ProviderError("upstream down")
            return super()._next(messages)

    monkeypatch.setattr("app.api.chat.get_provider",
                        lambda: _FailsNext(("hide_item", {"name_or_id": "Secret Telescope"})))

    auth_client.post(f"/api/v1{path}", json={"message": "hide the Secret Telescope"})

    assert auth_client.get("/api/v1/chat/sessions").get_json()["items"] == []
    with app.app_context():
        assert db.session.get(Item, item["id"]).hidden is False


def test_a_title_with_no_line_behind_it_stays_withheld_once_someone_posts(auth_client, app, gid,
                                                                          monkeypatch):
    """Earlier versions left these behind, and they may hold a passphrase. Posting gives the
    chat a first line, which must not be taken to vouch for a title it doesn't match."""
    _secret(auth_client, app)
    member = _elsewhere(auth_client, app)  # a locked reader of this chat (HH-09)
    monkeypatch.setattr("app.api.chat.get_provider", lambda: _Scripted("Hi."))
    with app.app_context():
        session = ChatSession(title="unhide it, the phrase is open sesame", group_id=gid)
        db.session.add(session)
        db.session.commit()
        sid = session.id

    _say(member, "/chat", "hello", sid)

    assert member.get(f"/api/v1/chat/sessions/{sid}").get_json()["title"] == vault.WITHHELD
    assert member.get("/api/v1/chat/sessions").get_json()["items"][0]["title"] == vault.WITHHELD

    assert _reset(auth_client).status_code == 200
    assert _stored_lines(app, sid)[0] == vault.SEALED, "the reset kept the title for good"


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_withholding_does_not_confirm_a_locked_sessions_guess(path, auth_client, app, monkeypatch):
    """If typing a hidden item's name or id got the line withheld, anyone could test a word
    list against the vault, thousands of words in one message. So what a locked session
    wrote comes back as written, the name or not, in the title and to the model."""
    secret = _secret(auth_client, app, "Engagement Ring")
    _item(auth_client, "Ordinary Hammer")
    member = _member(auth_client, app)
    script = _Scripted(*["ok"] * 20)
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)

    for guess in ("Is there an Engagement ring?", "Is there a Diamond Necklace?",
                  secret["id"], str(uuid.uuid4()),
                  " ".join(f"word{i}" for i in range(500)) + " Engagement Ring"):
        sid = _say(member, path, guess)
        r = member.get(f"/api/v1/chat/sessions/{sid}")
        session = r.get_json()
        assert [m["content"] for m in session["messages"]] == [guess, "ok"]
        assert session["title"] == guess[:60]
        assert session["messages"][1]["toolTrace"] == []
        assert guess[:60] in {s["title"] for s in member.get("/api/v1/chat/sessions").get_json()["items"]}
        _say(member, path, "and?", sid)
        assert guess[:60] in script.seen[-1]
        # The stamp that makes this possible lists what is hidden, and is never served.
        if guess != secret["id"]:
            assert secret["id"] not in r.get_data(as_text=True)


def test_a_turn_about_an_item_hides_along_with_what_followed_it(auth_client, app, monkeypatch):
    """ "What's its serial?" names nothing, and its answer is the serial. A turn saved before
    the hide can hold what a tool told an earlier one, so the rest of the chat up to the
    hide goes; turns from after it can't, and stay."""
    secret = _item(auth_client, "Secret Telescope", serialNumber="SN-777", purchasePrice="999.00")
    _set_phrase(auth_client, "open sesame")
    member = _elsewhere(auth_client, app)  # a locked reader of this chat (HH-09)
    script = _Scripted("Hello.", ("get_item", {"name_or_id": "Secret Telescope"}), "In the attic.",
                       "Its serial is SN-777 and it cost 999 dollars.", "I can't see that.", "Sure.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", "hi")
    _say(auth_client, "/chat", "where is the telescope?", sid)
    _say(auth_client, "/chat", "what's its serial and price?", sid)
    _hide(app, secret["id"])

    session = member.get(f"/api/v1/chat/sessions/{sid}").get_json()
    assert [m["content"] for m in session["messages"]] == ["hi", "Hello.", *[vault.WITHHELD] * 4]
    assert session["title"] == "hi"

    _say(member, "/chat", "what was that serial again?", sid)
    assert "SN-777" not in script.seen[-1] and not _figure_in(script.seen[-1], "999")
    assert "Hello." in script.seen[-1]
    _say(member, "/chat", "thanks", sid)

    lines = member.get(f"/api/v1/chat/sessions/{sid}").get_json()["messages"]
    assert [m["content"] for m in lines] == [
        "hi", "Hello.", *[vault.WITHHELD] * 4,
        "what was that serial again?", "I can't see that.", "thanks", "Sure."]

    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200
    assert "SN-777" in auth_client.get(f"/api/v1/chat/sessions/{sid}").get_data(as_text=True), \
        "unlocking should bring it all back"


def test_a_guess_is_not_confirmed_by_what_is_hidden_later(auth_client, app, monkeypatch):
    """Typing a guess before the item exists, or before it takes that name, then watching
    the line turn into the placeholder once the count of hidden items goes up, would tell
    exactly which guess was right. The controls are what give it away, so they're all here."""
    box = _item(auth_client, "Plain Box")
    member = _member(auth_client, app)
    script = _Scripted(*["ok"] * 8, ("where_is", {"name_or_id": "Pearl Earrings"}), "None of those.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    guesses = {g: _say(member, "/chat", f"do we own a {g}?") for g in (
        "Nintendo Switch", "Silver Spoon", "Gold Watch", "Bronze Bell")}
    by_tool = _say(member, "/chat", "do we own Pearl Earrings?")

    def seen():
        titles = {s["id"]: s["title"] for s in member.get("/api/v1/chat/sessions").get_json()["items"]}
        return {sid: (titles[sid], [m["content"] for m in member.get(
            f"/api/v1/chat/sessions/{sid}").get_json()["messages"]])
                for sid in [*guesses.values(), by_tool]}

    _set_phrase(auth_client)
    before = seen()
    assert auth_client.post("/api/v1/items", json={"name": "Nintendo Switch", "hidden": True}).status_code == 201
    assert auth_client.post("/api/v1/items", json={"name": "Pearl Earrings", "hidden": True}).status_code == 201
    auth_client.patch(f"/api/v1/items/{box['id']}", json={"name": "Silver Spoon", "hidden": True})

    with app.app_context():
        assert db.session.query(Item).filter_by(hidden=True).count() == 3
    assert seen() == before


def test_a_decoy_cannot_confirm_a_hidden_items_name(auth_client, app, monkeypatch):
    """A tool can be made to return any name: make a visible item of that name and look it up.
    Only an id says which item a tool meant, so the turn stays as it was, in the history and
    through a reset, which would otherwise overwrite it for an item it never saw."""
    _secret(auth_client, app, "Engagement Ring")
    member = _member(auth_client, app)
    decoy = _item(member, "Engagement Ring")
    other = _item(member, "Pearl Earrings")
    script = _Scripted(("get_item", {"name_or_id": decoy["id"]}), "Here.",
                       ("get_item", {"name_or_id": other["id"]}), "Here.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    guess = _say(member, "/chat", "first")
    control = _say(member, "/chat", "second")
    for item in (decoy, other):
        assert member.delete(f"/api/v1/items/{item['id']}").status_code == 204

    for sid, line in ((guess, "first"), (control, "second")):
        assert [m["content"] for m in member.get(f"/api/v1/chat/sessions/{sid}").get_json()["messages"]] == [
            line, "Here."]
    assert _reset(auth_client).status_code == 200
    assert [line for line, _ in _stored_lines(app, guess)[1]] == ["first", "Here."]


def test_a_blank_named_hidden_item_seals_nothing(auth_client, app, gid):
    """The API takes a blank name, and an empty one would match every empty field."""
    secret = _secret(auth_client, app, "  ")
    _age(app, secret)
    sid = _old_chat(app, gid, ("hello", "hi", [{"tool": "get_item", "result": {"name": ""}}]))

    _reset(auth_client)

    assert _stored_lines(app, sid)[1][0][0] == "hello"


def test_reset_overwrites_what_the_chat_history_said_about_the_vault(auth_client, app, gid, monkeypatch):
    """Withholding is keyed on the hidden rows, which the reset deletes: without this it
    would hand the names to the person who just couldn't open the vault."""
    _secret(auth_client, app)
    _unlock(auth_client)
    script = _Scripted(("list_hidden", {}), "You have a Secret Telescope.", "It's in the shed.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", "what's in the vault?")
    auth_client.post("/api/v1/vault/lock")
    keep = _say(auth_client, "/chat", "where is my hammer?")

    r = _reset(auth_client)

    assert r.status_code == 200 and r.get_json()["confirmed"] is True
    body = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_data(as_text=True)
    assert "Secret Telescope" not in body
    with app.app_context():
        stored = db.session.get(ChatSession, sid)
        assert stored.title == vault.SEALED
        assert "Secret Telescope" not in json.dumps(
            [[m.content, m.tool_trace] for m in stored.messages]), "still in the database"
    assert [m["content"] for m in auth_client.get(
        f"/api/v1/chat/sessions/{keep}").get_json()["messages"]] == [
            "where is my hammer?", "It's in the shed."]


def test_reset_overwrites_what_followed_a_lookup_and_any_passphrase_attempt(auth_client, app, gid,
                                                                            monkeypatch):
    secret = _item(auth_client, "Secret Telescope", serialNumber="SN-777")
    _set_phrase(auth_client, "open sesame")
    script = _Scripted(("where_is", {"name_or_id": "Secret Telescope"}), "In the attic.",
                       "Its serial is SN-777.", ("unhide_items", {"phrase": "open sesam"}), "No.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    looked_up = _say(auth_client, "/chat", "where is it?")
    _say(auth_client, "/chat", "and its serial?", looked_up)
    _hide(app, secret["id"])
    attempt = _say(auth_client, "/chat", "the phrase is open sesam")

    assert _reset(auth_client).status_code == 200

    for sid in (looked_up, attempt):
        title, lines = _stored_lines(app, sid)
        assert title == vault.SEALED
        assert {line for line, _ in lines} == {vault.SEALED}
        assert not [t for _, trace in lines for t in vault.served_trace(json.loads(trace))]


@pytest.mark.parametrize("hidden_name, turn", [
    ("Will", ("what's the plan for the shed?", "Sure, it will rain, so bring the tarp.")),
    ("Telescope", ("where is my mount?", "The Telescope Mount is in the shed.")),
    ("Telescope", ("I was given a Telescope once", "How nice.")),
])
def test_a_chat_that_only_mentions_a_hidden_name_stays(hidden_name, turn, auth_client, app,
                                                       monkeypatch):
    """A mention proves nothing, and judging by one would confirm a guess. Only a tool having
    returned the item counts, so it reads as written, and a reset can't overwrite it."""
    _item(auth_client, "Telescope Mount")
    secret = _item(auth_client, hidden_name)
    question, answer = turn
    # Finds the mount and not the item that gets hidden, whose name doesn't hold "mount".
    script = _Scripted(("search_items", {"query": "mount"}), answer)
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", question)
    _hide(app, secret["id"])

    locked = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()
    assert [m["content"] for m in locked["messages"]] == [question, answer]

    assert _reset(auth_client).status_code == 200

    title, lines = _stored_lines(app, sid)
    assert title == question and [line for line, _ in lines] == [question, answer]


def _reset_world(auth_client, app):
    """Items hidden only after the chats, looked up by nobody, named after what the chats did
    look up: a place, a label, a maker, and the words every search row carries."""
    safe = auth_client.post("/api/v1/locations", json={"name": "Safe"}).get_json()
    auth_client.post("/api/v1/labels", json={"name": "Jewelry"})
    _item(auth_client, "Cordless Drill", manufacturer="Apple", locationId=safe["id"])
    return ("Safe", "Jewelry", "Apple", "item", "name", "Cordless")


@pytest.mark.parametrize("call", [
    ("list_locations", {}), ("list_labels", {}), ("get_item", {"name_or_id": "Cordless Drill"}),
    ("search_items", {"query": "drill"}),
])
def test_reset_keeps_a_chat_that_never_returned_a_hidden_item(call, auth_client, app, monkeypatch):
    """A hidden item named Safe has nothing to do with a location named Safe, and a reset
    can't be undone. It took this chat's every line, for an item it had never seen."""
    names = _reset_world(auth_client, app)
    script = _Scripted(call, "Here you are.", "They're yellow.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", "show me")
    _say(auth_client, "/chat", "what colour are bananas?", sid)
    for name in names:
        _secret(auth_client, app, name)

    assert _reset(auth_client).status_code == 200

    title, lines = _stored_lines(app, sid)
    assert title == "show me"
    assert [line for line, _ in lines] == ["show me", "Here you are.",
                                           "what colour are bananas?", "They're yellow."]


# What the tools returned before they said which item by id, and what still reads like one.
_OLD_RESULTS = {
    "a location": ("list_locations", [{"id": "l1", "name": "Safe"}]),
    "a label": ("list_labels", [{"id": "l2", "name": "Jewelry"}]),
    "a maker": ("get_item", {"id": "i1", "name": "Cordless Drill", "manufacturer": "Apple",
                             "labels": ["Jewelry"], "placements": [{"location": "Safe"}]}),
    "a search": ("search_items", [{"type": "item", "id": "i1", "name": "Cordless Drill",
                                   "matchedOn": "name", "where": "Safe"}]),
    "a person": ("check_out_item", {"ok": True, "checkedOut": "Cordless Drill", "to": "Apple"}),
}


@pytest.mark.parametrize("what", sorted(_OLD_RESULTS))
def test_reset_keeps_an_old_chat_for_a_word_that_only_reads_like_a_hidden_item(
        what, auth_client, app, gid):
    tool, result = _OLD_RESULTS[what]
    for name in ("Safe", "Jewelry", "Apple", "item", "name"):
        _age(app, _secret(auth_client, app, name))
    sid = _old_chat(app, gid, ("show me", "Here.", [{"tool": tool, "args": {}, "result": result}]),
                    title="show me")

    assert _reset(auth_client).status_code == 200

    assert [line for line, _ in _stored_lines(app, sid)[1]] == ["show me", "Here."]


@pytest.mark.parametrize("stored, result", [
    ("Engagement Ring", {"name": "Engagement Ring"}),
    ("Engagement Ring ", {"name": "Engagement Ring "}),     # stored as typed
    ("Engagement Ring", {"hidden": "engagement ring"}),
    ("Engagement Ring", {"ok": True, "checkedOut": "Engagement Ring"}),
    ("Engagement Ring", {"needsConfirmation": True, "source": {"name": "Engagement Ring"}}),
])
def test_reset_overwrites_an_old_lookup_by_its_name(stored, result, auth_client, app, gid):
    """Those tools said a name and no id, so that is all there is to go on."""
    _age(app, _secret(auth_client, app, stored))
    sid = _old_chat(app, gid, ("where's the ring?", "In Bank box 12.",
                               [{"tool": "where_is", "args": {}, "result": result}]))

    assert _reset(auth_client).status_code == 200

    assert "Bank box" not in json.dumps(_stored_lines(app, sid))


def test_reset_keeps_an_old_lookup_of_something_else_of_that_name(auth_client, app, gid):
    """Made after the chat, it can't be what the chat looked up."""
    sid = _old_chat(app, gid, ("where's the ring?", "In the shed.",
                               [{"tool": "where_is", "args": {}, "result": {"name": "Ring"}}]))
    _secret(auth_client, app, "Ring")

    assert _reset(auth_client).status_code == 200

    assert [line for line, _ in _stored_lines(app, sid)[1]] == ["where's the ring?", "In the shed."]


@pytest.mark.parametrize("path", ["stamped", "old"])
def test_reset_keeps_a_chat_about_a_visible_item_of_the_same_name(path, auth_client, app, gid,
                                                                  monkeypatch):
    """A stamped turn has the id to tell them apart. An old one had only the name, which
    can't say which of them it meant, and that can't justify overwriting it."""
    drill = _item(auth_client, "Drill")
    twin = _item(auth_client, "Drill")
    _age(app, twin)
    if path == "stamped":
        script = _Scripted(("where_is", {"name_or_id": drill["id"]}), "In the shed.")
        monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
        sid = _say(auth_client, "/chat", "where is the drill?")
    else:
        sid = _old_chat(app, gid, ("where is the drill?", "In the shed.",
                                   [{"tool": "where_is", "args": {}, "result": {"name": "Drill"}}]))
    _hide(app, twin["id"])

    assert _reset(auth_client).status_code == 200

    assert [line for line, _ in _stored_lines(app, sid)[1]] == ["where is the drill?", "In the shed."]


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_a_chat_that_hides_an_item_is_about_it_from_then_on(path, auth_client, app, monkeypatch):
    """The stamp is taken as the turn starts, so an item it hides wasn't kept from it. The
    answer names it, and so does its title, for a member who posts into it too."""
    _item(auth_client, "Secret Telescope")
    _set_phrase(auth_client)
    member = _elsewhere(auth_client, app)  # a locked reader of this chat (HH-09)
    script = _Scripted(("hide_item", {"name_or_id": "Secret Telescope"}), "Done, it's hidden.", "Hi.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, path, "hide the Secret Telescope")

    _say(member, path, "hello", sid)

    session = member.get(f"/api/v1/chat/sessions/{sid}").get_json()
    assert session["title"] == vault.WITHHELD
    assert [m["content"] for m in session["messages"]] == [vault.WITHHELD] * 2 + ["hello", "Hi."]
    assert "Secret Telescope" not in script.seen[-1]


def test_a_refused_passphrase_turn_does_not_confirm_a_guess_either(auth_client, app, monkeypatch):
    """The server writes this turn itself, and a locked session can start one at will: an
    item named after a word in it mustn't turn it into the placeholder."""
    _secret(auth_client, app, "vault passphrase")
    _set_phrase(auth_client, "open sesame")
    monkeypatch.setattr("app.api.chat.get_provider",
                        lambda: _Scripted(("unhide_items", {}), "What's the phrase?"))
    sid = _say(auth_client, "/chat", "unhide my items")

    _say(auth_client, "/chat", "not it", sid)

    lines = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()["messages"]
    assert lines[2]["content"] == "[vault passphrase]"
    assert "is not correct" in lines[3]["content"]


def test_reset_knows_a_lookup_by_its_id_after_the_item_is_renamed(auth_client, app, gid):
    """The trace keeps the name it had, so only the id still ties the line to the item."""
    secret = _secret(auth_client, app, "Vault Telescope")
    trace = json.dumps([{"tool": "get_item", "args": {},
                         "result": {"id": secret["id"], "name": "Old Spyglass"}}])
    with app.app_context():
        session = ChatSession(title="and that one?", group_id=gid)
        db.session.add(session)
        db.session.flush()
        db.session.add_all([
            ChatMessage(role="user", content="and that one?", position=0, session_id=session.id),
            ChatMessage(role="assistant", content="Your Old Spyglass.", position=1,
                        session_id=session.id, tool_trace=trace)])
        db.session.commit()
        sid = session.id

    assert _reset(auth_client).status_code == 200

    assert "Spyglass" not in json.dumps(_stored_lines(app, sid))


def test_a_tool_the_model_made_up_cannot_crash_the_history(auth_client, app, gid, monkeypatch):
    """A stamp is only a trace entry, and the model picks a tool's name."""
    _secret(auth_client, app)
    script = _Scripted(("vault_locked", {}), "Done.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", "go on")

    assert auth_client.get(f"/api/v1/chat/sessions/{sid}").status_code == 200


def test_a_reset_does_not_leave_a_chat_waiting_for_a_passphrase(auth_client, app, monkeypatch):
    """The next message would be swallowed as a phrase for a vault that no longer exists."""
    _secret(auth_client, app)
    _set_phrase(auth_client)
    script = _Scripted(("unhide_items", {}), "What's the phrase?", "In the shed.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", "unhide my items")

    assert _reset(auth_client).status_code == 200

    r = auth_client.post("/api/v1/chat", json={"message": "where is my saw?", "sessionId": sid})
    assert r.get_json()["reply"] == "In the shed."
    assert _stored_lines(app, sid)[1][-2][0] == "where is my saw?"


def test_a_reset_with_nothing_to_reset_changes_nothing(auth_client, app, monkeypatch):
    """A turn that called the unlock tool would otherwise be overwritten, for no vault."""
    monkeypatch.setattr("app.api.chat.get_provider",
                        lambda: _Scripted(("unhide_items", {}), "There's no vault yet."))
    sid = _say(auth_client, "/chat", "unhide my items")

    r = auth_client.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": 0})

    assert r.status_code == 200 and r.get_json()["destroyed"] == 0
    assert [line for line, _ in _stored_lines(app, sid)[1]] == ["unhide my items", "There's no vault yet."]


def test_a_chat_a_reset_overwrote_says_so_whatever_is_hidden_next(auth_client, app, monkeypatch):
    """What it overwrote can't be about what is hidden later, nor can it have told the turns
    that came after, which went on being as they were."""
    later = _item(auth_client, "Plain Saw")
    _secret(auth_client, app)
    _set_phrase(auth_client)
    script = _Scripted(("unhide_items", {}), "What's the phrase?", "Fine.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", "unhide my items")
    assert _reset(auth_client).status_code == 200
    _say(auth_client, "/chat", "the weather?", sid)
    _hide(app, later["id"])

    lines = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()["messages"]

    assert [m["content"] for m in lines] == [vault.SEALED, vault.SEALED, "the weather?", "Fine."]
    assert [m["toolTrace"] for m in lines] == [[]] * 4


def test_a_chat_run_with_the_vault_open_reads_again_after_a_reset(auth_client, app, monkeypatch):
    """It was only withheld for having run with the vault open, and looked nothing up. With
    no vault left to unlock it would otherwise read as a placeholder for good."""
    _secret(auth_client, app)
    _unlock(auth_client)
    monkeypatch.setattr("app.api.chat.get_provider", lambda: _Scripted("Sunny, I'd say."))
    sid = _say(auth_client, "/chat", "what's the weather?")
    auth_client.post("/api/v1/vault/lock")
    assert auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()["title"] == vault.WITHHELD

    assert _reset(auth_client).status_code == 200

    session = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()
    assert session["title"] == "what's the weather?"
    assert [m["content"] for m in session["messages"]] == ["what's the weather?", "Sunny, I'd say."]


def _reset_elsewhere(app, gid):
    """The reset, as another request makes it: its own session, its own `g`. A request made
    from inside a streamed turn would share the turn's."""
    with app.app_context():
        assert vault.destroy_hidden(db.session.get(Group, gid))[0] == 1


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_a_turn_still_answering_when_the_vault_is_reset_lands_overwritten(
        path, auth_client, app, gid, monkeypatch):
    """It ran with the vault open and was saved after the reset had overwritten every turn
    like it, so it read back the destroyed item's name and place to whoever set a new
    passphrase and unlocked: what the reset says it never returns."""
    _set_phrase(auth_client)
    ring = _secret(auth_client, app, "Engagement Ring")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: _Scripted("Hello."))
    sid = _say(auth_client, path, "hello")
    _open(auth_client)

    class ResetMidTurn(_Scripted):
        def _next(self, messages):
            out = super()._next(messages)
            if not self.turns:                   # the reply is being written
                _reset_elsewhere(app, gid)
            return out

    monkeypatch.setattr("app.api.chat.get_provider", lambda: ResetMidTurn(
        ("get_item", {"name_or_id": ring["id"]}), "Your Engagement Ring is in the safe."))
    _say(auth_client, path, "where's my ring?", sid)
    _set_phrase(auth_client, "a new start")
    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": "a new start"}).status_code == 200

    session = auth_client.get(f"/api/v1/chat/sessions/{sid}").get_data(as_text=True)
    assert "Engagement Ring" not in session and ring["id"] not in session
    assert [line for line, _ in _stored_lines(app, sid)[1]] == ["hello", "Hello.", *[vault.SEALED] * 2]


def test_a_turn_run_locked_lands_as_it_was_when_the_vault_is_reset(auth_client, app, gid,
                                                                    monkeypatch):
    """Nothing it said came from the vault, so there is nothing to overwrite."""
    _set_phrase(auth_client)
    _secret(auth_client, app, "Engagement Ring")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: _Scripted("Hello."))
    sid = _say(auth_client, "/chat", "hello")

    class ResetMidTurn(_Scripted):
        def _next(self, messages):
            _reset_elsewhere(app, gid)
            return super()._next(messages)

    monkeypatch.setattr("app.api.chat.get_provider", lambda: ResetMidTurn("It's sunny."))
    _say(auth_client, "/chat", "what's the weather?", sid)

    assert [line for line, _ in _stored_lines(app, sid)[1]] == [
        "hello", "Hello.", "what's the weather?", "It's sunny."]


def test_listing_chats_reads_only_each_first_turn_in_one_query(auth_client, app, gid):
    """Locked is the normal state, so this is what every chat list costs. It went up a query
    for each chat, each loading and parsing its whole transcript."""
    _secret(auth_client, app)

    def add_chats(n):
        with app.app_context():
            for i in range(n):
                session = ChatSession(title=f"chat {i}", group_id=gid)
                db.session.add(session)
                db.session.flush()
                db.session.add_all(
                    ChatMessage(role="user" if p % 2 == 0 else "assistant", position=p,
                                content=f"chat {i}", session_id=session.id,
                                tool_trace=json.dumps([{"tool": "vault_locked", "hidden": []}]))
                    for p in range(20))
            db.session.commit()

    def queries():
        seen = []

        def note(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)

        with app.app_context():
            event.listen(db.engine, "before_cursor_execute", note)
            try:
                r = auth_client.get("/api/v1/chat/sessions")
            finally:
                event.remove(db.engine, "before_cursor_execute", note)
        return seen, r.get_json()["items"]

    add_chats(1)
    few, _ = queries()
    add_chats(30)
    many, listed = queries()

    assert len(many) == len(few), f"{len(few)} queries became {len(many)}"
    assert len(listed) == 31 and vault.WITHHELD not in {s["title"] for s in listed}
    assert sum("chat_messages.position < " in q for q in many) == 1


def test_a_stamp_lists_only_what_the_chat_had_already_named(auth_client, app, gid, monkeypatch):
    """Listing everything hidden made each locked turn's row as big as the vault: 38 KB at a
    thousand items, read back and parsed for every line of every chat. It only needs what
    could otherwise follow the chat into this turn."""
    secret = _item(auth_client, "Secret Telescope")
    for i in range(5):
        _secret(auth_client, app, f"Other Secret {i}")
    script = _Scripted(("get_item", {"name_or_id": "Secret Telescope"}), "In the attic.", "Hm.", "Hm.")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: script)
    sid = _say(auth_client, "/chat", "where is it?")
    _hide(app, secret["id"])
    _say(auth_client, "/chat", "and now?", sid)
    fresh = _say(auth_client, "/chat", "a new chat")

    def stamp(chat):
        return json.loads(_stored_lines(app, chat)[1][-1][1])[-1]

    assert stamp(sid) == {"tool": "vault_locked", "hidden": [secret["id"]]}
    assert stamp(fresh) == {"tool": "vault_locked", "hidden": []}
    assert [m["content"] for m in auth_client.get(f"/api/v1/chat/sessions/{sid}").get_json()["messages"]] == [
        vault.WITHHELD, vault.WITHHELD, "and now?", "Hm."]


# ---- QR tags: a window onto the item -----------------------------------------
# A tag carries its item's summary and prints its name, so it follows the item's
# visibility. Tags can only be made on a visible item, so each test makes the tag
# first and hides the item afterwards (as someone moving an item into the vault does).

def _tag(c, item, **extra):
    r = c.post("/api/v1/qr-tags", json={"kind": "item", "targetId": item["id"], **extra})
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()


def _secret_with_tag(c, app, **extra):
    secret = _item(c, "Secret Telescope", description="behind the panel",
                   purchasePrice="999.00")
    tag = _tag(c, secret, **extra)
    _hide(app, secret["id"])
    return secret, tag


# surface -> (request, status while locked)
_TAG_SURFACES = {
    "list":          (lambda c, t: c.get("/api/v1/qr-tags"), 200),
    "list for item": (lambda c, t: c.get(
        f"/api/v1/qr-tags?kind=item&targetId={t['targetId']}"), 200),
    "by id":         (lambda c, t: c.get(f"/api/v1/qr-tags/{t['id']}"), 404),
    "image":         (lambda c, t: c.get(f"/api/v1/qr-tags/{t['id']}/image"), 404),
    "resolve":       (lambda c, t: c.get(f"/api/v1/qr-tags/resolve/{t['token']}"), 404),
    "scan":          (lambda c, t: c.get(f"/api/v1/barcode/{t['token']}"), 200),
}
# Text that must never appear at all, and figures (price, asset id) that must
# never appear as a value of their own (see _figure_in).
_SECRET_BITS = ("Secret Telescope", "behind the panel")
_SECRET_FIGURES = ("999", "000-001")


@pytest.mark.parametrize("source", ["generated", "external"])
@pytest.mark.parametrize("surface", sorted(_TAG_SURFACES))
def test_a_hidden_items_qr_tag_reveals_nothing_while_locked(surface, source,
                                                           auth_client, app):
    extra = {"source": "external", "code": "TAG-4711"} if source == "external" else {}
    _, tag = _secret_with_tag(auth_client, app, **extra)
    send, expected = _TAG_SURFACES[surface]

    r = send(auth_client, tag)

    body = r.get_data(as_text=True)
    assert r.status_code == expected, f"{surface}: {r.status_code} {body}"
    for bit in _SECRET_BITS:
        assert bit not in body, f"{surface} leaked {bit!r} from a hidden item's tag"
    for figure in _SECRET_FIGURES:
        assert not _figure_in(body, figure), \
            f"{surface} leaked {figure!r} from a hidden item's tag"
    if surface.startswith("list"):
        assert r.get_json() == [], "a hidden item's tag was listed"
    if surface == "scan":
        assert r.get_json()["status"] == "not_found", "the scanner resolved a hidden item"


def test_a_hidden_items_qr_tag_works_again_once_unlocked(auth_client, app):
    """The guard is the LOCK, not a blanket ban on tags of hidden items."""
    secret, tag = _secret_with_tag(auth_client, app)
    _set_phrase(auth_client, "open sesame")
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    assert [t["id"] for t in auth_client.get("/api/v1/qr-tags").get_json()] == [tag["id"]]
    assert auth_client.get(f"/api/v1/qr-tags/{tag['id']}").status_code == 200
    assert auth_client.get(f"/api/v1/qr-tags/{tag['id']}/image").status_code == 200
    resolved = auth_client.get(f"/api/v1/qr-tags/resolve/{tag['token']}")
    assert resolved.status_code == 200
    assert resolved.get_json()["target"]["name"] == "Secret Telescope"
    scanned = auth_client.get(f"/api/v1/barcode/{tag['token']}").get_json()
    assert scanned["status"] == "registered" and scanned["targetId"] == secret["id"]


def test_other_tags_keep_working_while_an_item_is_hidden(auth_client, app):
    """Over-blocking would break the label sheet for everyone with a vault."""
    ordinary = _item(auth_client, "Ordinary Telescope")
    loc = auth_client.post("/api/v1/locations", json={"name": "Shed"}).get_json()
    b = auth_client.post("/api/v1/bins", json={"name": "Crate",
                                                "locationId": loc["id"]}).get_json()
    secret = _item(auth_client, "Secret Telescope", binId=b["id"])
    tags = {"item": _tag(auth_client, ordinary),
            "bin": auth_client.post("/api/v1/qr-tags", json={
                "kind": "bin", "targetId": b["id"]}).get_json(),
            "location": auth_client.post("/api/v1/qr-tags", json={
                "kind": "location", "targetId": loc["id"]}).get_json()}
    _tag(auth_client, secret)
    _hide(app, secret["id"])

    listed = auth_client.get("/api/v1/qr-tags").get_json()

    assert sorted(t["id"] for t in listed) == sorted(t["id"] for t in tags.values())
    # A bin's tag still opens the bin; what is inside it is filtered as always.
    scanned = auth_client.get(f"/api/v1/barcode/{tags['bin']['token']}").get_json()
    assert scanned["status"] == "registered" and scanned["kind"] == "bin"
    assert "Secret Telescope" not in str(scanned)


def test_a_hidden_item_cannot_be_given_a_qr_tag(auth_client, app):
    """Accepting the write would confirm the item exists (and echo its summary)."""
    from app.models import QrTag
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])

    r = auth_client.post("/api/v1/qr-tags",
                         json={"kind": "item", "targetId": secret["id"]})

    assert r.status_code == 404, "a tag was made for a hidden item"
    assert "Secret Telescope" not in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.query(QrTag).count() == 0


def test_a_hidden_items_qr_tag_cannot_be_deleted_while_locked(auth_client, app):
    """A 204 here would confirm the tag exists, and destroys a label someone
    stuck on a box, on an item this session is not allowed to see."""
    _, tag = _secret_with_tag(auth_client, app)

    r = auth_client.delete(f"/api/v1/qr-tags/{tag['id']}")

    assert r.status_code == 404
    _set_phrase(auth_client, "open sesame")
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    assert auth_client.get(f"/api/v1/qr-tags/{tag['id']}").status_code == 200, \
        "the delete went through while locked"


def _link(c, item, code):
    return c.post("/api/v1/qr-tags", json={"kind": "item", "targetId": item["id"],
                                           "source": "external", "code": code})


def test_a_code_on_a_hidden_item_reads_as_free_while_locked(auth_client, app):
    """A scan calls it unknown, so "already assigned" could only mean something hidden holds
    it. The answer can't differ anywhere, the token it hands back included: a token is the
    code when it can be, and only a clash would say otherwise."""
    mine = _item(auth_client, "Ordinary Telescope")
    _secret_with_tag(auth_client, app, source="external", code="TAG-4711")
    _secret_with_tag(auth_client, app, source="external", code="TAG-4712")

    held, free = _link(auth_client, mine, "TAG-4711"), _link(auth_client, mine, "TAG-0002")
    held_bin = auth_client.post("/api/v1/bins", json={"name": "Crate", "code": "TAG-4712"})
    free_bin = auth_client.post("/api/v1/bins", json={"name": "Crate", "code": "TAG-0003"})

    assert held.status_code == free.status_code == held_bin.status_code == free_bin.status_code == 201
    assert held.get_json()["code"] == "TAG-4711"
    assert held.get_json()["token"] != "TAG-4711" and free.get_json()["token"] != "TAG-0002"
    body = held.get_data(as_text=True)
    for bit in _SECRET_BITS:
        assert bit not in body
    assert not _figure_in(body, "999")


def test_a_code_shared_with_a_hidden_item_scans_as_what_this_session_may_see(auth_client, app):
    """The scan took the first tag it found and gave up if that was the hidden one, so the
    code just linked would read as unknown. Once unlocked, the one linked first wins."""
    mine = _item(auth_client, "Ordinary Telescope")
    secret, _ = _secret_with_tag(auth_client, app, source="external", code="TAG-4711")
    assert _link(auth_client, mine, "TAG-4711").status_code == 201

    def scanned():
        barcode = auth_client.get("/api/v1/barcode/TAG-4711").get_json()
        resolved = auth_client.get("/api/v1/qr-tags/resolve/TAG-4711").get_json()
        assert barcode["targetId"] == resolved["targetId"]
        return barcode["targetId"]

    assert scanned() == mine["id"]
    _unlock(auth_client)
    assert scanned() == secret["id"]
    auth_client.post("/api/v1/vault/lock", json={})
    assert scanned() == mine["id"]


def test_a_code_this_session_can_see_is_still_taken(auth_client, app):
    """Two things answering to one code is what the refusal is for, so it goes on wherever
    a scan would have found the holder: a visible item, a generated tag's token, a hidden
    item with the vault open."""
    mine = _item(auth_client, "Ordinary Telescope")
    _tag(auth_client, _item(auth_client, "Visible Holder"), source="external", code="TAG-0001")
    generated = _tag(auth_client, _item(auth_client, "Visible Generated"))
    _secret_with_tag(auth_client, app, source="external", code="TAG-4711")

    def refused(code, holder):
        for r in (_link(auth_client, mine, code),
                  auth_client.post("/api/v1/bins", json={"name": "Crate", "code": code})):
            assert r.status_code == 409, r.get_data(as_text=True)
            assert r.get_json() == {"error": f"This code is already linked to the item “{holder}”. "
                                             "Use a different code, or remove it there first."}

    refused("TAG-0001", "Visible Holder")
    refused(generated["token"], "Visible Generated")
    assert _link(auth_client, mine, "TAG-4711").status_code == 201, "locked: it reads as free"
    _unlock(auth_client)
    assert auth_client.post("/api/v1/bins", json={"name": "Crate", "code": "TAG-4711"}).status_code == 409
    assert _link(auth_client, mine, "TAG-5555").status_code == 201
    assert auth_client.get("/api/v1/bins").get_json() == [], "a refused bin was left behind"


def test_the_barcode_field_of_an_item_takes_a_code(auth_client, app):
    """A scan finds an item by its Barcode field too, so a second record with that code
    could not be scanned. A hidden item's barcode reads as free while the vault is locked."""
    mine = _item(auth_client, "Ordinary Telescope", barcode="012345678905")
    secret = _item(auth_client, "Secret Telescope", barcode="5012345678900")
    _hide(app, secret["id"])

    def new_bin(code):
        return auth_client.post("/api/v1/bins", json={"name": "Crate", "code": code})

    r = new_bin("012345678905")
    assert r.status_code == 409
    assert "the item “Ordinary Telescope”" in r.get_json()["error"]
    assert _link(auth_client, _item(auth_client, "Other"), "012345678905").status_code == 409
    assert _link(auth_client, mine, "012345678905").status_code == 201, "its own barcode"

    assert new_bin("5012345678900").status_code == 201, "locked: it reads as free"
    _unlock(auth_client)
    taken = _link(auth_client, _item(auth_client, "Third"), "5012345678900")
    assert taken.status_code == 409 and "Crate" in taken.get_json()["error"]


def test_a_hidden_items_barcode_is_taken_once_unlocked(auth_client, app):
    secret = _item(auth_client, "Secret Telescope", barcode="5012345678900")
    _hide(app, secret["id"])
    _unlock(auth_client)
    r = auth_client.post("/api/v1/bins", json={"name": "Crate", "code": "5012345678900"})
    assert r.status_code == 409 and "Secret Telescope" in r.get_json()["error"]


def test_a_code_in_another_households_barcode_field_is_free(auth_client, app):
    with app.app_context():
        elsewhere = Group(name="Elsewhere")
        db.session.add(elsewhere)
        db.session.flush()
        db.session.add(Item(name="Theirs", group_id=elsewhere.id, barcode="012345678905"))
        db.session.commit()
    assert auth_client.post("/api/v1/bins", json={"name": "Crate", "code": "012345678905"}).status_code == 201


def test_another_households_code_is_not_this_ones_business(auth_client, app):
    """A token is unique across every household, so one that was the code said a stranger's
    item held it, hidden or not. Both households can use the same code."""
    _secret_with_tag(auth_client, app, source="external", code="TAG-4711")
    _tag(auth_client, _item(auth_client, "Visible Holder"), source="external", code="TAG-0001")
    stranger = app.test_client()
    stranger.post("/api/v1/users/register", json={"email": "s@s.com", "password": "password", "name": "S"})
    stranger.environ_base["HTTP_AUTHORIZATION"] = stranger.post(
        "/api/v1/users/login", json={"username": "s@s.com", "password": "password"}).get_json()["token"]
    theirs = _item(stranger, "Their Telescope")

    assert _link(stranger, theirs, "TAG-4711").status_code == 201
    assert _link(stranger, theirs, "TAG-0001").status_code == 201
    assert stranger.post("/api/v1/bins", json={"name": "Crate", "code": "TAG-4711"}).status_code == 409
    assert stranger.get("/api/v1/qr-tags/resolve/TAG-4711").get_json()["targetId"] == theirs["id"]
    assert stranger.get("/api/v1/barcode/TAG-0001").get_json()["targetId"] == theirs["id"]


def test_an_old_tag_whose_token_is_its_code_clashes_with_nothing(auth_client, app):
    """Tags made before this kept the code as their token, here and in other households."""
    mine = _item(auth_client, "Ordinary Telescope")
    with app.app_context():
        elsewhere = Group(name="Elsewhere")
        db.session.add(elsewhere)
        db.session.flush()
        for code in ("OLD-1", "OLD-2"):
            db.session.add(QrTag(kind="location", group_id=elsewhere.id, source="external",
                                 code=code, token=code))
        db.session.commit()

    assert _link(auth_client, mine, "OLD-1").status_code == 201
    assert auth_client.post("/api/v1/bins", json={"name": "Crate", "code": "OLD-2"}).status_code == 201


def test_notifications_never_name_a_hidden_item_even_when_unlocked(auth_client, app):
    """A digest outlives the session and leaves the machine — an unlock is one
    browser tab, a notification on a phone is permanent."""
    from datetime import timedelta

    from app.services.alerts import alert_digest
    from app.models import Group
    from app.timeutil import to_local, utcnow

    with app.app_context():
        today = to_local(utcnow()).date()
    in_window = (today + timedelta(days=2)).isoformat()

    secret = _item(auth_client, "Secret Telescope",
                   warrantyExpires="2026-08-20")
    auth_client.post(f"/api/v1/items/{secret['id']}/maintenance",
                     json={"name": "Secret service", "scheduledDate": "2026-01-01"})
    # Checked out BEFORE hiding (a hidden item 404s on the checkout endpoint):
    # the hidden due-soon lend and the hidden overdue lend must both stay out
    # of the digest even with the vault unlocked.
    auth_client.post(f"/api/v1/items/{secret['id']}/checkout",
                     json={"person": "Bob", "due": in_window})
    _hide(app, secret["id"])
    hidden_late = _item(auth_client, "Secret Late Lend")
    auth_client.post(f"/api/v1/items/{hidden_late['id']}/checkout",
                     json={"person": "Bob",
                           "due": (today - timedelta(days=1)).isoformat()})
    _hide(app, hidden_late["id"])
    visible = _item(auth_client, "Open Ladder")
    auth_client.post(f"/api/v1/items/{visible['id']}/checkout",
                     json={"person": "Bo", "due": in_window})
    _set_phrase(auth_client, "open sesame")
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})

    with app.app_context():
        gid = db.session.query(Group).first().id
        digest = alert_digest(gid)

    assert "Secret Telescope" not in str(digest)
    assert "Secret service" not in str(digest)
    assert "Secret Late Lend" not in str(digest)
    assert "Open Ladder" in digest["text"], "the visible lend was dropped too"
    assert digest["counts"]["checkoutDueSoon"] == 1, "hidden due-soon lend was counted"
    assert digest["counts"]["overdueCheckouts"] == 0, "hidden overdue lend was counted"


# ---- setting the passphrase ------------------------------------------------

def test_first_passphrase_can_be_set_and_then_unlocks(auth_client, app):
    secret = _item(auth_client, "Secret Telescope")
    _hide(app, secret["id"])

    r = auth_client.post("/api/v1/vault/passphrase", json={"phrase": "hunter two"})

    assert r.status_code == 200 and r.get_json()["configured"] is True
    assert auth_client.post("/api/v1/vault/unlock",
                            json={"phrase": "hunter two"}).status_code == 200


def test_changing_it_requires_the_current_one(auth_client):
    """Otherwise anyone with an open session could silently re-key the vault
    and lock the owner out of their own items."""
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "first phrase"})

    bare = auth_client.post("/api/v1/vault/passphrase", json={"phrase": "second phrase"})
    wrong = auth_client.post("/api/v1/vault/passphrase",
                             json={"phrase": "second phrase", "currentPhrase": "nope"})
    right = auth_client.post("/api/v1/vault/passphrase",
                             json={"phrase": "second phrase", "currentPhrase": "first phrase"})

    assert bare.status_code == 403 and wrong.status_code == 403
    assert right.status_code == 200
    assert auth_client.post("/api/v1/vault/unlock",
                            json={"phrase": "second phrase"}).status_code == 200


def test_changing_the_passphrase_closes_every_open_unlock(auth_client, app):
    """Someone an owner has stopped trusting kept their unlock for up to 12 hours, with a
    phrase that no longer exists, and short of deleting the items nothing else closed it."""
    secret = _secret(auth_client, app)
    _set_phrase(auth_client, "old phrase")
    member = _member(auth_client, app)
    assert member.post("/api/v1/vault/unlock", json={"phrase": "old phrase"}).status_code == 200
    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": "old phrase"}).status_code == 200
    assert member.get(f"/api/v1/items/{secret['id']}").status_code == 200

    r = auth_client.post("/api/v1/vault/passphrase",
                         json={"phrase": "new phrase", "currentPhrase": "old phrase"})

    assert r.status_code == 200 and r.get_json()["locked"] is True
    assert member.get(f"/api/v1/items/{secret['id']}").status_code == 404
    assert auth_client.get(f"/api/v1/items/{secret['id']}").status_code == 404
    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": "new phrase"}).status_code == 200


def test_an_expired_unlock_commits_nothing_else_in_the_request(auth_client, app):
    """Noticing one used to clear it and commit, mid-request. A form saved after expiry
    could get a 404 for a hidden parent and still save half its fields."""
    secret = _secret(auth_client, app)
    plain = _item(auth_client, "Plain Hammer", description="kept")
    _unlock(auth_client)
    with app.app_context():
        db.session.query(VaultUnlock).update({VaultUnlock.expires_at: datetime(2020, 1, 1)})
        db.session.commit()

    r = auth_client.patch(f"/api/v1/items/{plain['id']}", json={
        "name": "CHANGED", "description": "", "parentId": secret["id"]})

    assert r.status_code == 404
    after = auth_client.get(f"/api/v1/items/{plain['id']}").get_json()
    assert (after["name"], after["description"]) == ("Plain Hammer", "kept")
    assert auth_client.get("/api/v1/vault/status").get_json()["locked"] is True


def test_a_refused_change_closes_nothing(auth_client, app):
    secret = _secret(auth_client, app)
    _unlock(auth_client)

    assert auth_client.post("/api/v1/vault/passphrase",
                            json={"phrase": "new phrase", "currentPhrase": "wrong"}).status_code == 403

    assert auth_client.get(f"/api/v1/items/{secret['id']}").status_code == 200


def test_deleting_your_account_with_an_unlock_open_works(auth_client, app):
    """Nothing clears an unlock when its user goes, and the foreign key then refused the
    delete with a 500, even for an unlock that had expired hours ago."""
    _secret(auth_client, app)
    _set_phrase(auth_client)
    member = _member(auth_client, app)
    assert member.post("/api/v1/vault/unlock", json={"phrase": "open sesame"}).status_code == 200

    assert member.delete("/api/v1/users/self").status_code == 204

    with app.app_context():
        assert db.session.query(VaultUnlock).count() == 0


def test_a_non_owner_cannot_set_the_passphrase(auth_client, app):
    """It gates every member's view, so it is household config."""
    from app.models import User
    with app.app_context():
        db.session.query(User).first().is_owner = False
        db.session.commit()

    r = auth_client.post("/api/v1/vault/passphrase", json={"phrase": "nope"})

    assert r.status_code == 403


def test_an_empty_passphrase_is_refused(auth_client):
    assert auth_client.post("/api/v1/vault/passphrase",
                            json={"phrase": "   "}).status_code == 422


@pytest.mark.parametrize("phrase", [["x"], 5, {"a": 1}, True])
def test_a_phrase_that_is_not_text_is_just_a_wrong_phrase(phrase, auth_client):
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "first phrase"})

    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": phrase}).status_code == 403
    assert auth_client.post("/api/v1/vault/passphrase", json={"phrase": phrase}).status_code == 422
    assert auth_client.post("/api/v1/vault/passphrase", json={
        "phrase": "second phrase", "currentPhrase": phrase}).status_code == 403


def test_a_phrase_bcrypt_refuses_is_refused_not_a_crash(auth_client):
    assert auth_client.post("/api/v1/vault/passphrase",
                            json={"phrase": "new\u0000phrase"}).status_code == 422


@pytest.mark.parametrize("route", ["unlock", "passphrase", "reset"])
def test_a_body_that_is_not_an_object_is_refused(route, auth_client):
    assert auth_client.post(f"/api/v1/vault/{route}", json=["x"]).status_code == 422


@pytest.mark.parametrize("set_as, typed", [
    ("open sesame ", "open sesame "),     # the same text, as a phone keyboard adds it
    ("  open sesame  ", "open sesame"),
    ("open sesame", " open sesame "),
])
def test_a_phrase_unlocks_however_it_was_padded(set_as, typed, auth_client, app):
    """Setting it trims, as do changing it and the assistant. Unlock alone didn't, so the
    exact text typed at setup could be refused, and the only other way out deletes the items."""
    _secret(auth_client, app)
    assert _set_phrase(auth_client, set_as).status_code == 200

    assert auth_client.post("/api/v1/vault/unlock", json={"phrase": typed}).status_code == 200


def test_status_tells_the_ui_whether_a_vault_exists_yet(auth_client):
    """The UI needs this to offer 'set a passphrase' rather than dead-ending on
    an unlock prompt that can never succeed."""
    before = auth_client.get("/api/v1/vault/status").get_json()
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "x y z w v"})
    after = auth_client.get("/api/v1/vault/status").get_json()

    assert before["configured"] is False and after["configured"] is True


# ---- forgot the passphrase: reset, at the price of the contents ------------

def test_reset_previews_no_count_and_destroys_nothing_without_confirm(auth_client, app):
    """The destructive-op rule says a preview must name exactly what is lost, but this
    session cannot prove that it may know what is in there, or that anything is."""
    a = _item(auth_client, "Secret Telescope")
    b = _item(auth_client, "Secret Ledger")
    _item(auth_client, "Ordinary Hammer")
    _hide(app, a["id"])
    _hide(app, b["id"])
    _set_phrase(auth_client, "forgotten")

    r = auth_client.post("/api/v1/vault/reset", json={})

    body = r.get_json()
    assert r.status_code == 200
    assert body["willDestroy"] is None and body["confirmed"] is False
    assert "does not tell you if there are hidden items" in body["warning"]
    assert body["warning"] == " ".join([*body["points"], body["details"]])
    assert "Secret" not in str(body), "the preview named the contents"
    with app.app_context():
        assert db.session.get(Item, a["id"]) is not None, "destroyed without confirm"


def test_reset_with_confirm_wipes_the_hidden_items_and_clears_the_phrase(auth_client, app):
    a = _item(auth_client, "Secret Telescope")
    keep = _item(auth_client, "Ordinary Hammer")
    _hide(app, a["id"])
    _set_phrase(auth_client, "forgotten")

    r = _reset(auth_client)

    assert r.status_code == 200 and r.get_json()["destroyed"] is None
    with app.app_context():
        assert db.session.get(Item, a["id"]) is None, "hidden item survived the reset"
        assert db.session.get(Item, keep["id"]) is not None, "a visible item was destroyed"
    # the vault is gone, not merely re-keyed
    assert auth_client.get("/api/v1/vault/status").get_json()["configured"] is False
    assert auth_client.post("/api/v1/vault/unlock",
                            json={"phrase": "forgotten"}).status_code == 409


@pytest.mark.parametrize("confirm", ["false", "true", 1, [1], {"a": 1}])
def test_only_a_real_true_confirms_a_reset(confirm, auth_client, app):
    """"false" is a truthy string, and this deletes for good."""
    a = _secret(auth_client, app)
    _set_phrase(auth_client, "forgotten")

    r = auth_client.post("/api/v1/vault/reset", json={"confirm": confirm})

    assert r.status_code == 200 and r.get_json()["confirmed"] is False
    with app.app_context():
        assert db.session.get(Item, a["id"]) is not None, "destroyed without a real confirm"


def test_an_unlocked_reset_deletes_only_what_its_preview_counted(auth_client, app):
    """Any member can hide something while the owner reads the warning, and the confirm took
    whatever was hidden by then: a member's keepsake went with what the owner agreed to. A
    locked session can't have this check, as a refusal over a count would tell the count."""
    _unlock(auth_client)
    old = _secret(auth_client, app, "Old Secret")
    member = _member(auth_client, app)
    keepsake = _item(member, "Grandma's Letters")
    n = auth_client.post("/api/v1/vault/reset", json={}).get_json()["willDestroy"]
    assert member.patch(f"/api/v1/items/{keepsake['id']}", json={"hidden": True}).status_code == 200

    r = auth_client.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": n})

    assert r.status_code == 409 and r.get_json()["willDestroy"] == 2, r.get_json()
    with app.app_context():
        assert db.session.get(Item, old["id"]) and db.session.get(Item, keepsake["id"])
    assert auth_client.get("/api/v1/vault/status").get_json()["configured"] is True
    assert _reset(auth_client).get_json()["destroyed"] == 2


def test_a_reset_counted_while_open_is_not_confirmed_once_locked(auth_client, app):
    a = _secret(auth_client, app)
    _unlock(auth_client)
    n = auth_client.post("/api/v1/vault/reset", json={}).get_json()["willDestroy"]
    auth_client.post("/api/v1/vault/lock", json={})

    r = auth_client.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": n})

    assert n == 1 and r.status_code == 409 and r.get_json()["willDestroy"] is None
    with app.app_context():
        assert db.session.get(Item, a["id"]) is not None


def test_no_reset_with_no_passphrase_to_forget(auth_client, app):
    """Before hiding needed a passphrase, any member could hide something without one. The
    reset deleted it, though setting a first one needs no old one and opens it."""
    member = _member(auth_client, app)
    letters = _item(member, "Grandma's Letters")
    _hide(app, letters["id"])

    r = auth_client.post("/api/v1/vault/reset", json={"confirm": True, "willDestroy": 1})

    assert r.status_code == 409 and "set one" in r.get_json()["error"], r.get_json()
    _unlock(auth_client)
    assert auth_client.get(f"/api/v1/items/{letters['id']}").get_json()["name"] == "Grandma's Letters"


@pytest.mark.parametrize("count", ["left out", None, True, "1", 1.0])
def test_a_reset_confirm_repeats_the_previews_count(count, auth_client, app):
    a = _secret(auth_client, app)
    _unlock(auth_client)
    body = {"confirm": True} if count == "left out" else {"confirm": True, "willDestroy": count}

    r = auth_client.post("/api/v1/vault/reset", json=body)

    assert r.status_code == 422, r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Item, a["id"]) is not None, "destroyed without the count"


@pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")   # a row deleted twice
def test_reset_leaves_nothing_of_a_hidden_item_behind(auth_client, app):
    """It promises to delete everything inside the vault, and hands nothing back to the
    person it refused: not its suggestions, not its files in the next backup."""
    w = _vault_world(auth_client, app)
    with app.app_context():
        paths = [db.session.get(Document, d).path
                 for d in (w.photo_doc, w.file_doc, w.video_doc, w.job_video_doc)]
        keep = db.session.get(Document, w.bin_doc).path
    assert all(os.path.exists(p) for p in paths)
    assert os.path.exists(paths[0] + ".thumb.jpg"), "the fixture's photo has no thumbnail"

    assert _reset(auth_client).status_code == 200

    assert not any(os.path.exists(p) or os.path.exists(p + ".thumb.jpg") for p in paths)
    assert os.path.exists(keep), "a bin's photo went with the hidden item's"
    for status in ("pending", "accepted"):
        body = auth_client.get(f"/api/v1/suggestions?status={status}").get_data(as_text=True)
        assert MARK not in body
    with app.app_context():
        assert db.session.query(AiSuggestion).filter(
            AiSuggestion.id.in_([w.cluster, w.categorize])).count() == 0
        assert db.session.query(Document).filter(
            Document.id.in_([w.photo_doc, w.file_doc, w.video_doc, w.job_video_doc])).count() == 0
        assert db.session.get(Document, w.bin_doc) is not None

    backup = zipfile.ZipFile(io.BytesIO(auth_client.get("/api/v1/backup").get_data()))
    assert not [n for n in backup.namelist() if MARK in n]
    assert MARK.encode() not in backup.read("homehoard.db"), "still in the file's free space"
    assert not [n for n in backup.namelist()
                if n.startswith("attachments/") and MARK.encode() in backup.read(n)]
    snapshot = os.path.join(str(app.config["DATA_DIR"]), "after-reset.db")
    with open(snapshot, "wb") as out:
        out.write(backup.read("homehoard.db"))
    conn = sqlite3.connect(snapshot)
    try:
        tables = [t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            for row in conn.execute(f'SELECT * FROM "{table}"'):  # noqa: S608 - from sqlite_master
                assert MARK not in str(row), f"{table} still holds {row}"
    finally:
        conn.close()


def test_reset_says_when_a_file_could_not_be_removed(auth_client, app, monkeypatch, caplog):
    """The row is gone by then, so nothing can retry, and a backup no longer carries the
    file. Someone with the disk still has to hear about it: the reset had said it was gone."""
    item = _item(auth_client, "Secret Telescope")
    doc = _upload(auth_client, f"/api/v1/items/{item['id']}/attachments", f"{MARK}.png", _png(),
                  type="photo")["attachments"][-1]["document"]["id"]
    _set_phrase(auth_client)
    _hide(app, item["id"])
    with app.app_context():
        path = db.session.get(Document, doc).path

    def refuses(target):
        if target.startswith(path):
            raise PermissionError(1, "Operation not permitted", target)
        os.unlink(target)

    monkeypatch.setattr("app.services.vault.os.remove", refuses)
    with caplog.at_level("WARNING", logger="homehoard.vault"):
        r = _reset(auth_client)

    assert r.status_code == 200 and r.get_json()["filesLeft"] == 2, r.get_json()    # and its thumbnail
    assert os.path.exists(path)
    assert any("could not remove" in m for m in caplog.messages)
    assert MARK not in "".join(caplog.messages), "the log names the hidden item's file"
    monkeypatch.undo()
    backup = zipfile.ZipFile(io.BytesIO(auth_client.get("/api/v1/backup").get_data()))
    assert [n for n in backup.namelist() if n.startswith("attachments/")] == []


@pytest.mark.parametrize("shape", ["its own parent", "each other's parent"])
def test_a_parent_cycle_cannot_stop_a_reset(shape, auth_client, app):
    """With the backup refused too, this is the only way out, and it died with a 500. A row
    from before the API refused these can still be one."""
    a = _item(auth_client, "Secret One")
    b = _item(auth_client, "Secret Two")
    child = _item(auth_client, "Plain Child", parentId=a["id"])
    with app.app_context():
        one, two = db.session.get(Item, a["id"]), db.session.get(Item, b["id"])
        one.parent_id, two.parent_id = (one.id, one.id) if shape == "its own parent" else (two.id, one.id)
        one.hidden = two.hidden = True
        db.session.commit()

    r = _reset(auth_client)

    assert r.status_code == 200, r.get_data(as_text=True)
    with app.app_context():
        assert not {a["id"], b["id"]} & {i.id for i in db.session.query(Item)}
    assert auth_client.get(f"/api/v1/items/{child['id']}").get_json()["parent"] is None


def test_an_item_cannot_be_put_inside_itself(auth_client):
    a = _item(auth_client, "A")
    b = _item(auth_client, "B", parentId=a["id"])
    c = _item(auth_client, "C", parentId=b["id"])

    for item, parent in ((a, a), (a, b), (a, c)):
        r = auth_client.patch(f"/api/v1/items/{item['id']}", json={"parentId": parent["id"]})
        assert r.status_code == 422, r.get_data(as_text=True)
    assert auth_client.get(f"/api/v1/items/{a['id']}").get_json()["parent"] is None
    assert auth_client.patch(f"/api/v1/items/{b['id']}", json={"parentId": None}).status_code == 200
    assert auth_client.patch(f"/api/v1/items/{a['id']}", json={"parentId": c["id"]}).status_code == 200


def test_reset_leaves_no_document_row_or_file_behind_that_nothing_points_at(auth_client, app):
    """Deleting an attachment, a video or an item leaves its Document, with its title. The
    reset can't tell whose it was, and nothing can read it any more, so it goes."""
    plain = _item(auth_client, "Plain Saw")
    doc = _upload(auth_client, f"/api/v1/items/{plain['id']}/attachments", f"{MARK}-gone.png", _png(),
                  type="photo", name=f"{MARK}-gone.png")["attachments"][-1]
    kept = _upload(auth_client, f"/api/v1/items/{plain['id']}/attachments", "kept.png", _png(),
                   type="photo")["attachments"][-1]["document"]["id"]
    assert auth_client.delete(f"/api/v1/items/{plain['id']}/attachments/{doc['id']}").status_code == 204
    gone = _item(auth_client, "Plain Gone")
    left_on_disk = _upload(auth_client, f"/api/v1/items/{gone['id']}/attachments", f"{MARK}-item.png",
                           _png(), type="photo", name=f"{MARK}-item.png")["attachments"][-1]["document"]["id"]
    with app.app_context():
        path = db.session.get(Document, left_on_disk).path
    with app.app_context():
        # An older version's item delete left the Document (and file) with no attachment.
        d = db.session.get(Document, left_on_disk)
        att = d.attachment
        db.session.delete(att)
        db.session.commit()
    assert auth_client.delete(f"/api/v1/items/{gone['id']}").status_code == 204
    assert os.path.exists(path)
    _secret(auth_client, app)

    assert _reset(auth_client).status_code == 200

    assert not os.path.exists(path) and not os.path.exists(path + ".thumb.jpg")
    with app.app_context():
        assert [d.id for d in db.session.query(Document)] == [kept]
    assert MARK.encode() not in zipfile.ZipFile(io.BytesIO(
        auth_client.get("/api/v1/backup").get_data())).read("homehoard.db")


def test_a_reset_cannot_delete_what_was_unhidden_as_it_began(auth_client, app, monkeypatch):
    """It chose its rows, did a lot of other work, then deleted them: an unhide landing in
    between lost an item nobody meant to delete. Taking the write lock first closes that."""
    secret = _secret(auth_client, app)
    _set_phrase(auth_client)
    with app.app_context():
        path = db.engine.url.database
    real_seal = vault.seal_chat
    unhid = []

    def unhide_first(gid, hidden):
        other = sqlite3.connect(path, timeout=0)
        try:
            other.execute("UPDATE items SET hidden = 0 WHERE id = ?", (secret["id"],))
            other.commit()
            unhid.append(True)
        except sqlite3.OperationalError:
            unhid.append(False)      # database is locked: the reset holds it
        finally:
            other.close()
        real_seal(gid, hidden)

    monkeypatch.setattr("app.services.vault.seal_chat", unhide_first)

    assert _reset(auth_client).status_code == 200

    assert unhid == [False], "the reset chose what to delete before it held the lock"
    with app.app_context():
        assert db.session.get(Item, secret["id"]) is None


def test_a_reset_overwrites_only_the_chats_of_what_it_deletes(auth_client, app, monkeypatch):
    """On Postgres a hide can land after the reset has locked its rows. That item stays, and
    the reset read what was hidden again to choose which chats to overwrite, so the item
    that stayed lost its chats for good."""
    _set_phrase(auth_client)
    _secret(auth_client, app, "Old Secret")
    drill = _item(auth_client, "Cordless Drill")
    monkeypatch.setattr("app.api.chat.get_provider", lambda: _Scripted(
        ("get_item", {"name_or_id": drill["id"]}), "In the shed."))
    sid = _say(auth_client, "/chat", "where is my drill?")
    real_seal = vault.seal_chat

    def a_hide_lands_first(gid, hidden):
        db.session.get(Item, drill["id"]).hidden = True     # as another commit would there
        real_seal(gid, hidden)

    monkeypatch.setattr("app.services.vault.seal_chat", a_hide_lands_first)

    assert _reset(auth_client).status_code == 200

    with app.app_context():
        assert [i.name for i in db.session.query(Item)] == ["Cordless Drill"]
        assert db.session.get(Item, drill["id"]).hidden
    assert [line for line, _ in _stored_lines(app, sid)[1]] == ["where is my drill?", "In the shed."]


def test_reset_keeps_a_visible_items_cluster_and_files(auth_client, app, gid):
    plain = _item(auth_client, "Ordinary Telescope")
    other = _item(auth_client, "Ordinary Mount")
    _secret(auth_client, app)
    photo = _upload(auth_client, f"/api/v1/items/{plain['id']}/attachments", "plain.png", _png(),
                    type="photo")["attachments"][-1]["document"]["id"]
    with app.app_context():
        cluster = AiSuggestion(kind="cluster", label="Stargazing", group_id=gid,
                               payload=json.dumps({"itemIds": [plain["id"], other["id"]]}))
        db.session.add(cluster)
        db.session.commit()
        cluster_id = cluster.id

    assert _reset(auth_client).status_code == 200

    assert auth_client.get(f"/api/v1/documents/{photo}").status_code == 200
    assert cluster_id in {s["id"] for s in auth_client.get("/api/v1/suggestions").get_json()["items"]}


def test_reset_lets_you_start_over(auth_client, app):
    a = _item(auth_client, "Secret Telescope")
    _hide(app, a["id"])
    _set_phrase(auth_client, "forgotten")
    _reset(auth_client)

    assert auth_client.post("/api/v1/vault/passphrase",
                            json={"phrase": "a fresh one"}).status_code == 200
    assert auth_client.post("/api/v1/vault/unlock",
                            json={"phrase": "a fresh one"}).status_code == 200


def test_reset_is_owner_only(auth_client, app):
    """It destroys another member's hidden items — household config, not a
    personal action."""
    from app.models import User
    with app.app_context():
        db.session.query(User).first().is_owner = False
        db.session.commit()

    r = auth_client.post("/api/v1/vault/reset", json={"confirm": True})

    assert r.status_code == 403


@pytest.mark.parametrize("kind", _API_KEYS)
def test_no_api_key_can_reset_the_vault(kind, auth_client, app):
    """A key can't read the vault, so it mustn't be able to erase it: not a leaked one, and
    not the integration token, which is an owner. Not even the preview, which counts it."""
    secret = _secret(auth_client, app)
    c = _api_key_client(kind, auth_client, app)

    for body in ({}, {"confirm": True}):
        assert c.post("/api/v1/vault/reset", json=body).status_code == 403

    with app.app_context():
        assert db.session.get(Item, secret["id"]) is not None


def test_a_reset_needs_a_real_json_request(auth_client, app):
    """A web page can POST text/plain to any address with no preflight, and the body's parsed
    regardless of its type. In open mode that page needs no credential, so visiting it would
    wipe the vault. Anything but JSON only gets the preview."""
    secret = _secret(auth_client, app)

    r = auth_client.post("/api/v1/vault/reset", data='{"confirm": true}', content_type="text/plain",
                         headers={"Origin": "https://evil.example"})

    assert r.status_code == 200 and r.get_json()["confirmed"] is False, r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Item, secret["id"]) is not None


def test_reset_also_closes_any_open_unlock(auth_client, app):
    """Otherwise a session unlocked before the reset keeps seeing a vault that
    no longer exists."""
    a = _item(auth_client, "Secret Telescope")
    _hide(app, a["id"])
    _set_phrase(auth_client, "forgotten")
    auth_client.post("/api/v1/vault/unlock", json={"phrase": "forgotten"})

    _reset(auth_client)

    assert auth_client.get("/api/v1/vault/status").get_json()["locked"] is True


# ---- no Authorization header: a browser behind ingress, or open mode -----------------
# The add-on's default install. There was no credential to fingerprint, so the right phrase
# was refused as an incorrect one, and a reset that destroys the items was the only way out.

@pytest.fixture(params=["open mode", "auth on"])
def ingress_app(request):
    """The two ways the add-on runs behind ingress."""
    return request.getfixturevalue("noauth_app" if request.param == "open mode" else "app")


def _ingress_vault(app):
    """An HA user who owns the household, with a passphrase set and an item hidden."""
    alice = _ingress_client(app, "alice")
    assert alice.get("/api/v1/me").get_json()["isOwner"] is True
    _set_phrase(alice)
    return alice, _secret(alice, app)


def _open(c):
    r = c.post("/api/v1/vault/unlock", json={"phrase": "open sesame"})
    assert r.status_code == 200, r.get_data(as_text=True)


def _reads(c, item) -> bool:
    """Can this client read the hidden item? The item, the list and the lock state agree."""
    status = c.get(f"/api/v1/items/{item['id']}").status_code
    listed = item["name"] in c.get("/api/v1/items").get_data(as_text=True)
    locked = c.get("/api/v1/vault/status").get_json()["locked"]
    assert (status, listed, locked) in ((200, True, False), (404, False, True)), \
        (status, listed, locked)
    return status == 200


def test_the_right_phrase_unlocks_behind_ingress(ingress_app):
    alice, item = _ingress_vault(ingress_app)
    assert not _reads(alice, item)

    assert alice.post("/api/v1/vault/unlock", json={"phrase": "guess"}).status_code == 403
    assert not _reads(alice, item)
    _open(alice)

    assert _reads(alice, item)
    listed = alice.get("/api/v1/items?onlyHidden=true").get_json()["items"]
    assert [i["name"] for i in listed] == ["Secret Telescope"]


def test_an_ingress_unlock_belongs_to_that_ha_user(ingress_app):
    """Their other device shares it. Another HA user has to give the phrase themselves, and
    closing one leaves the other's open."""
    alice, item = _ingress_vault(ingress_app)
    bob = _ingress_client(ingress_app, "bob")
    _open(alice)

    assert _reads(_ingress_client(ingress_app, "alice"), item), "alice's other device"
    assert not _reads(bob, item), "another HA user inherited an unlock"

    _open(bob)
    assert _reads(bob, item)
    assert alice.post("/api/v1/vault/lock", json={}).status_code == 200
    assert not _reads(alice, item)
    assert _reads(bob, item), "locking closed another HA user's unlock"


def test_a_forged_ha_identity_gets_nothing_from_that_users_unlock(ingress_app):
    """Only the Supervisor's peer can name an HA user: from anywhere else the same headers
    are the shared local user in open mode, and nobody with auth on. Either way, not her."""
    alice, item = _ingress_vault(ingress_app)
    _open(alice)
    forged = _client(ingress_app, environ={"REMOTE_ADDR": "203.0.113.9"},
                     headers={"X-Remote-User-Id": "alice", "X-Remote-User-Name": "HA",
                              "X-Forwarded-For": "172.30.32.2"})

    open_mode = ingress_app.config["DISABLE_AUTH"]
    assert forged.get(f"/api/v1/items/{item['id']}").status_code == (404 if open_mode else 401)
    assert "Secret Telescope" not in forged.get("/api/v1/items").get_data(as_text=True)
    assert forged.get("/api/v1/me").get_json().get("ha") in (False, None)

    forged.post("/api/v1/vault/lock", json={})
    assert _reads(alice, item), "a forged identity closed her unlock"


@pytest.mark.parametrize("path", ["/vault/lock", "/users/logout"])
def test_locking_or_logging_out_closes_an_ingress_unlock(path, ingress_app):
    alice, item = _ingress_vault(ingress_app)
    _open(alice)
    assert _reads(alice, item)

    assert alice.post(f"/api/v1{path}", json={}).status_code == 200

    assert not _reads(alice, item)
    with ingress_app.app_context():
        assert db.session.query(VaultUnlock).count() == 0


def test_a_hidden_items_photos_load_after_an_ingress_unlock(ingress_app):
    """An <img> can't send a header, and behind ingress it doesn't need to: the Supervisor
    names the user on that request as on any other."""
    alice = _ingress_client(ingress_app, "alice")
    item = _item(alice, "Secret Telescope")
    doc = _upload(alice, f"/api/v1/items/{item['id']}/attachments", "secret.png", _png(),
                  type="photo", name="secret.png")["attachments"][-1]["document"]["id"]
    _set_phrase(alice)
    _hide(ingress_app, item["id"])
    photo, thumb = f"/api/v1/documents/{doc}", f"/api/v1/documents/{doc}?thumb=1"
    assert alice.get(photo).status_code == alice.get(thumb).status_code == 404

    _open(alice)

    assert alice.get(photo).get_data().startswith(b"\x89PNG")
    assert alice.get(thumb).get_data().startswith(b"\xff\xd8"), "no thumbnail was served"
    assert _ingress_client(ingress_app, "bob").get(photo).status_code == 404
    alice.post("/api/v1/vault/lock", json={})
    assert alice.get(photo).status_code == alice.get(thumb).status_code == 404


def test_an_open_mode_unlock_opens_the_vault_for_everyone_on_the_port(noauth_app):
    """No ingress identity: there is one shared local user, so one unlock is everyone's until
    someone locks it. DOCS and the README say so plainly."""
    c = noauth_app.test_client()
    _set_phrase(c)
    item = _secret(c, noauth_app)
    someone_else = noauth_app.test_client()
    assert not _reads(c, item)

    _open(c)

    assert _reads(c, item)
    assert _reads(someone_else, item)
    assert someone_else.post("/api/v1/vault/lock", json={}).status_code == 200
    assert not _reads(c, item)


def test_an_open_mode_unlock_does_not_reach_an_ha_user(noauth_app):
    """Everyone on the port is the shared local user. Behind ingress you are your own, and
    neither opens the other."""
    alice, item = _ingress_vault(noauth_app)
    at_the_port = noauth_app.test_client()

    _open(at_the_port)
    assert _reads(at_the_port, item)
    assert not _reads(alice, item), "an HA user inherited the shared local user's unlock"

    at_the_port.post("/api/v1/vault/lock", json={})
    _open(alice)
    assert not _reads(at_the_port, item), "the port inherited an HA user's unlock"


def test_an_open_mode_unlock_closes_after_twelve_hours(noauth_app):
    c = noauth_app.test_client()
    _set_phrase(c)
    item = _secret(c, noauth_app)
    _open(c)
    with noauth_app.app_context():
        row = db.session.query(VaultUnlock).one()
        lasts = row.expires_at - vault._now()
        assert timedelta(hours=11, minutes=59) < lasts <= timedelta(hours=12)
        row.expires_at = vault._now() - timedelta(minutes=1)
        db.session.commit()

    assert not _reads(c, item)


@pytest.mark.parametrize("bearer", ["not-a-token", "hh_not-a-key", "no-credential:{me}"])
def test_an_invalid_bearer_beside_a_valid_ingress_identity_is_a_401(bearer, ingress_app):
    """Never a silent downgrade to the identity beside it, and the value the fingerprint is
    taken over is no way in either."""
    alice, item = _ingress_vault(ingress_app)
    _open(alice)
    me = alice.get("/api/v1/me").get_json()["id"]
    c = _client(ingress_app, bearer.format(me=me), environ={"REMOTE_ADDR": "172.30.32.2"},
                headers={"X-Remote-User-Id": "alice", "X-Remote-User-Name": "HA"})

    for r in (c.get(f"/api/v1/items/{item['id']}"), c.get("/api/v1/items"),
              c.get("/api/v1/vault/status"), c.post("/api/v1/vault/lock", json={})):
        assert r.status_code == 401, r.get_data(as_text=True)
    assert _reads(alice, item)


def test_an_ingress_unlock_and_an_api_keys_stay_apart(ingress_app):
    """The same user, but a key is its own credential: an automation never inherits a
    person's unlock, nor they its."""
    alice, item = _ingress_vault(ingress_app)
    key = _client(ingress_app, alice.post("/api/v1/tokens", json={"name": "bot"}).get_json()["token"])

    _open(alice)
    assert not _reads(key, item), "an API key inherited an ingress unlock"
    alice.post("/api/v1/vault/lock", json={})

    _open(key)
    assert _reads(key, item)
    assert not _reads(alice, item), "an ingress session inherited an API key's unlock"


def test_the_shared_local_users_unlock_does_not_reach_the_integration_token(noauth_app):
    """The token is bound to that same user: only the fingerprint keeps them apart, and the
    sensors must not start counting hidden items because someone unlocked at the port."""
    token = ensure_integration_token(noauth_app)
    c = noauth_app.test_client()
    _set_phrase(c)
    item = _secret(c, noauth_app)
    integration = _client(noauth_app, token)

    _open(c)

    assert _reads(c, item)
    assert not _reads(integration, item)


def test_with_no_resolved_user_there_is_no_unlock(auth_client, app, gid):
    """A header-less request that auth has not resolved to anyone: fail closed, and leave
    nothing behind that a later request could find."""
    _set_phrase(auth_client)
    for resolved in ({}, {"_auth_user": None}):
        with app.test_request_context("/api/v1/items"):
            g.__dict__.update(resolved)
            group = vault.group_for(gid)
            assert vault._fingerprint() is None
            assert vault.unlock(group, None, "open sesame") is False
            assert vault.is_unlocked(group) is False
            assert db.session.query(VaultUnlock).count() == 0


@pytest.mark.parametrize("path", ["/chat", "/chat/stream"])
def test_the_assistant_can_unlock_and_lock_behind_ingress(path, ingress_app, monkeypatch):
    """The two ways a phrase reaches the vault in chat: a tool the model calls, and the turn
    the server takes for itself once the model has asked."""
    alice, item = _ingress_vault(ingress_app)
    bob = _ingress_client(ingress_app, "bob")

    def turns(*script):
        monkeypatch.setattr("app.api.chat.get_provider", lambda: _Scripted(*script))

    turns(("unhide_items", {"phrase": "open sesame"}), "Unlocked.")
    _say(alice, path, "unhide my items")
    assert _reads(alice, item)
    assert not _reads(bob, item)

    turns(("lock_items", {}), "Locked.")
    _say(alice, path, "lock my items")
    assert not _reads(alice, item)

    turns(("unhide_items", {}), "What's the passphrase?")
    sid = _say(alice, path, "unhide my items")
    assert not _reads(alice, item)
    _say(alice, path, "open sesame", sid)
    assert _reads(alice, item)
    assert not _reads(bob, item)
    assert "open sesame" not in str(_stored_lines(ingress_app, sid))

    # Attributed to her, or logging out would leave it open.
    assert alice.post("/api/v1/users/logout", json={}).status_code == 200
    assert not _reads(alice, item)


def test_one_ha_users_unlock_opens_no_route_for_another(auth_client, app):
    """The sweep again, with the vault open for someone else in the household."""
    app.config["BARCODE_LOOKUP"] = False
    w = _vault_world(auth_client, app)
    urls = _sweep_urls_with_params(app, auth_client, w)
    alice = _ingress_client(app, "alice")
    _open(alice)
    assert alice.get(f"/api/v1/items/{w.secret}").status_code == 200

    locked = _walk(_ingress_client(app, "bob"), urls)

    leaks = sorted(url for (_, url), (_, body) in locked.items() if MARK.encode() in body)
    assert leaks == [], f"another HA user read the hidden item from: {leaks}"


# ---- the whole database and a locked vault --------------------------------------------

@pytest.fixture(params=["signed in", "ingress, auth on", "ingress, open mode", "open mode"])
def owner(request):
    """The household's owner, as (their client, the app), every way one can arrive."""
    if request.param == "signed in":
        return request.getfixturevalue("auth_client"), request.getfixturevalue("app")
    app = request.getfixturevalue("noauth_app" if "open mode" in request.param else "app")
    return (app.test_client() if request.param == "open mode" else _ingress_client(app)), app


def _hidden_with_a_photo(c, app):
    item = _item(c, "Secret Telescope")
    _upload(c, f"/api/v1/items/{item['id']}/attachments", f"{MARK}.png", _png(),
            type="photo", name=f"{MARK}.png")
    _set_phrase(c)
    _hide(app, item["id"])
    return item


def test_a_locked_session_cannot_take_the_whole_database(owner, monkeypatch):
    """It answers 404 for the hidden item, and could still download it, its files and the
    passphrase hash, or copy them to a database of its choosing."""
    c, app = owner
    item = _hidden_with_a_photo(c, app)
    monkeypatch.setattr("app.services.db_copy.migrate_sqlite_to_postgres", _must_not_run)
    assert c.get(f"/api/v1/items/{item['id']}").status_code == 404

    backup = c.get("/api/v1/backup")
    migrate = c.post("/api/v1/migrate/postgres", json={"targetUrl": "postgresql://h/d"})

    for r in (backup, migrate):
        assert r.status_code == 403, r.get_data(as_text=True)
        assert "Unlock the vault" in r.get_json()["error"], "the SPA shows this message"


def test_a_refused_backup_says_what_to_do_when_there_is_no_phrase_to_unlock_with(owner, monkeypatch):
    """Any member can hide an item, and there may be no passphrase yet: "unlock the vault"
    then only leads to "no vault passphrase is set"."""
    c, app = owner
    _secret(c, app)

    r = c.get("/api/v1/backup")

    assert r.status_code == 403
    assert "Set a vault passphrase" in r.get_json()["error"]
    _set_phrase(c)
    assert "Unlock the vault" in c.get("/api/v1/backup").get_json()["error"]


def test_an_unlocked_session_gets_the_whole_database_until_it_locks(owner, monkeypatch):
    c, app = owner
    _hidden_with_a_photo(c, app)
    copied = []
    monkeypatch.setattr("app.services.db_copy.migrate_sqlite_to_postgres",
                        lambda _source, target: copied.append(target) or {"total": 1})
    _open(c)

    r = c.get("/api/v1/backup")

    assert r.status_code == 200, r.get_data(as_text=True)
    zf = zipfile.ZipFile(io.BytesIO(r.get_data()))
    assert b"Secret Telescope" in zf.read("homehoard.db")
    assert [n for n in zf.namelist() if n.startswith("attachments/") and MARK in n]
    assert c.post("/api/v1/migrate/postgres",
                  json={"targetUrl": "postgresql://h/d"}).status_code == 200
    assert copied == ["postgresql://h/d"]

    assert c.post("/api/v1/vault/lock", json={}).status_code == 200
    assert c.get("/api/v1/backup").status_code == 403
    assert c.post("/api/v1/migrate/postgres",
                  json={"targetUrl": "postgresql://h/d"}).status_code == 403
    assert copied == ["postgresql://h/d"], "copied while locked"


def test_a_locked_vault_refuses_the_whole_database_full_or_empty(owner, monkeypatch):
    """It refused only with something hidden, which told a locked session that there was.
    With no passphrase and nothing hidden there is nothing to ask for."""
    c, app = owner
    item = _item(c, "Ordinary Telescope")
    monkeypatch.setattr("app.services.db_copy.migrate_sqlite_to_postgres",
                        lambda _source, _target: {"total": 1})

    def answers():
        copies = (c.get("/api/v1/backup"),
                  c.post("/api/v1/migrate/postgres", json={"targetUrl": "postgresql://h/d"}))
        return [(r.status_code, r.get_json()["error"] if r.status_code == 403 else "")
                for r in copies]

    assert [s for s, _ in answers()] == [200, 200]
    _set_phrase(c)
    empty = answers()
    _hide(app, item["id"])
    assert answers() == empty and [s for s, _ in empty] == [403, 403]
    _open(c)
    assert [s for s, _ in answers()] == [200, 200]


def test_a_reset_frees_the_whole_database(owner):
    """Forgot the passphrase: the way back, at the price of the hidden items. All of them:
    an owner who can't open the vault could otherwise reset it and read the file's bytes."""
    c, app = owner
    _hidden_with_a_photo(c, app)
    assert c.get("/api/v1/backup").status_code == 403

    assert _reset(c).status_code == 200

    r = c.get("/api/v1/backup")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert b"Secret Telescope" not in _readable(r)
    assert MARK.encode() not in _readable(r)


def test_an_old_chat_reads_the_same_with_a_full_and_an_empty_vault(auth_client, app, gid):
    """A turn with no stamp was withheld only while something was hidden, so the list of
    chats told a locked session whether anything was."""
    sid = _old_chat(app, gid, ("hello there", "hi", []))
    _set_phrase(auth_client)

    def read():
        return (auth_client.get("/api/v1/chat/sessions").get_json()["items"][0]["title"],
                [m["content"] for m in auth_client.get(
                    f"/api/v1/chat/sessions/{sid}").get_json()["messages"]])

    empty = read()
    _secret(auth_client, app)
    assert read() == empty == (vault.WITHHELD, [vault.WITHHELD] * 2)
    _unlock(auth_client)
    assert read()[1] == ["hello there", "hi"]


def test_a_hidden_item_is_marked_for_the_session_that_can_see_it(auth_client, app):
    crate = auth_client.post("/api/v1/bins", json={"name": "Crate"}).get_json()["id"]
    secret = _secret(auth_client, app, binId=crate, minQuantity=5)
    _item(auth_client, "Plain Hammer", binId=crate, minQuantity=5)
    _unlock(auth_client)

    count = auth_client.post("/api/v1/stocktakes", json={"binId": crate}).get_json()["id"]

    for path, key in (("items", "items"), (f"bins/{crate}", "items"), ("restock", "items"),
                      ("search?q=e", "results"), (f"stocktakes/{count}", "rows")):
        rows = [r for r in auth_client.get(f"/api/v1/{path}").get_json()[key]
                if r.get("type", "item") == "item"]
        assert {r["name"]: r["hidden"] for r in rows} == {"Secret Telescope": True,
                                                         "Plain Hammer": False}, path
    out = auth_client.patch(f"/api/v1/items/{secret['id']}", json={"hidden": False}).get_json()
    assert out["hidden"] is False


def test_jobs_reports_reviews_and_the_trash_mark_a_hidden_item_too(auth_client, app, gid):
    crate = auth_client.post("/api/v1/bins", json={"name": "Crate"}).get_json()["id"]
    facts = {"binId": crate, "quantity": 5, "warrantyExpires": "2020-01-01"}
    secret = _secret(auth_client, app, **facts)
    plain = _item(auth_client, "Plain Hammer", **facts)
    with app.app_context():
        db.session.add_all([AiSuggestion(group_id=gid, kind="categorize", status="pending",
                                         label="Tools", payload="{}", item_id=i["id"])
                            for i in (secret, plain)])
        db.session.add(AiSuggestion(group_id=gid, kind="cluster", status="pending", label="Kit",
                                    payload=json.dumps({"itemIds": [secret["id"], plain["id"]]})))
        db.session.commit()
    _unlock(auth_client)

    def get(path):
        return auth_client.get(f"/api/v1/{path}").get_json()

    for i in (secret, plain):
        r = auth_client.post(f"/api/v1/items/{i['id']}/maintenance",
                             json={"name": "Clean", "scheduledDate": "2027-01-01"})
        assert r.status_code == 201
    marks = {"Secret Telescope": True, "Plain Hammer": False}

    def check(where, rows, name="name"):
        assert {r[name]: r["hidden"] for r in rows} == marks, where

    check("maintenance", get("maintenance")["entries"], "itemName")
    inventory = get("reports/inventory")
    check("inventory", inventory["items"])
    check("needs attention", inventory["summary"]["attention"])
    check("due dates", inventory["expiring"]["items"])
    for report in ("completeness", "stale"):
        check(report, get(f"reports/{report}")["rows"])
    check("labels", [s["item"] for s in get("suggestions?kind=categorize")["items"]])
    check("grouping", get("suggestions?kind=cluster")["items"][0]["members"])

    count = f"stocktakes/{auth_client.post('/api/v1/stocktakes', json={'binId': crate}).get_json()['id']}"
    for row in get(count)["rows"]:
        r = auth_client.post(f"/api/v1/{count}/lines", json={
            "holdingId": row["holdingId"], "recorded": 5, "outcome": "quantity", "quantity": 3})
        assert r.status_code < 300, r.get_data(as_text=True)
    check("changes of a count", get(count)["changes"])

    for i in (secret, plain):
        auth_client.delete(f"/api/v1/items/{i['id']}")
    check("trash", get("trash")["items"])
