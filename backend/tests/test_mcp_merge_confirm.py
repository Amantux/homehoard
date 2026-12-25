"""HH-04 (MCP half): merge_duplicate_items is two-step, bound server-side.

The first call only previews and hands out a confirm token; confirm=true merges
only with a live token from a preview of the same two items by the same caller.
The merge returns REST's undo payload, and undo_merge reverses it.
"""
import asyncio

import httpx
import pytest

import mcp_server
from app.integration_token import ensure_integration_token


@pytest.fixture()
def rest(app, monkeypatch):
    integ = ensure_integration_token(app)
    client = httpx.Client(transport=httpx.WSGITransport(app=app),
                          base_url="http://hh.test/api/v1",
                          headers={"Authorization": f"Bearer {integ}"})
    monkeypatch.setattr(mcp_server, "_HTTP", client)
    monkeypatch.setattr(mcp_server, "_BARE_TOKEN", "")   # no acting key: the integration household
    monkeypatch.setattr(mcp_server, "_MERGE_PREVIEWS", {})

    def make(name, **extra):
        r = client.post("/items", json={"name": name, **extra})
        assert r.status_code == 201, r.text
        return r.json()["id"]
    yield client, make
    client.close()


def _exists(client, item_id):
    return client.get(f"/items/{item_id}").status_code == 200


def test_confirm_true_on_a_first_call_merges_nothing(rest):
    client, make = rest
    keep, src = make("Cordless Drill"), make("Drill (dup)", notes="from the garage")
    out = mcp_server.merge_duplicate_items(keep, src, confirm=True)
    assert out["needsConfirmation"] is True
    assert out["confirmToken"]
    assert _exists(client, src)


def test_preview_names_what_is_lost_then_token_merges_and_undo_restores(rest):
    client, make = rest
    keep = make("Cordless Drill", notes="keeper notes")
    src = make("Drill (dup)", notes="duplicate notes")
    preview = mcp_server.merge_duplicate_items(keep, src)
    assert preview["needsConfirmation"] is True
    assert preview["willDelete"] == "Drill (dup)"
    assert preview["willLose"] == {"notes": "duplicate notes"}
    assert _exists(client, src)

    done = mcp_server.merge_duplicate_items(keep, src, confirm=True,
                                            confirm_token=preview["confirmToken"])
    assert done["ok"] is True
    assert not _exists(client, src)
    assert done["undo"]["keepId"] == keep
    assert done["undo"]["source"]["notes"] == "duplicate notes"

    undone = mcp_server.undo_merge(done["undo"])
    assert undone["ok"] is True and undone["restored"] == "Drill (dup)"
    again = mcp_server.undo_merge(done["undo"])
    assert "error" in again and "hh.test" not in again["error"]


def test_token_is_single_use(rest):
    client, make = rest
    keep, src = make("Hammer"), make("Hammer 2")
    tok = mcp_server.merge_duplicate_items(keep, src)["confirmToken"]
    other = make("Hammer 3")
    # A wrong pairing consumes the token without merging anything...
    out = mcp_server.merge_duplicate_items(keep, other, confirm=True, confirm_token=tok)
    assert out.get("needsConfirmation") is True and _exists(client, other)
    # ...so it cannot then be replayed for the pairing it was minted for.
    out = mcp_server.merge_duplicate_items(keep, src, confirm=True, confirm_token=tok)
    assert out.get("needsConfirmation") is True and _exists(client, src)


def test_token_is_bound_to_the_caller(rest, monkeypatch):
    client, make = rest
    keep, src = make("Saw"), make("Saw copy")
    monkeypatch.setattr(mcp_server, "_caller_fingerprint", lambda: "caller-a")
    tok = mcp_server.merge_duplicate_items(keep, src)["confirmToken"]
    monkeypatch.setattr(mcp_server, "_caller_fingerprint", lambda: "caller-b")
    out = mcp_server.merge_duplicate_items(keep, src, confirm=True, confirm_token=tok)
    assert out.get("needsConfirmation") is True and _exists(client, src)


def test_expired_token_is_refused(rest, monkeypatch):
    client, make = rest
    keep, src = make("Level"), make("Level copy")
    tok = mcp_server.merge_duplicate_items(keep, src)["confirmToken"]
    real = mcp_server.time.monotonic
    monkeypatch.setattr(mcp_server.time, "monotonic",
                        lambda: real() + mcp_server._MERGE_PREVIEW_TTL + 1)
    out = mcp_server.merge_duplicate_items(keep, src, confirm=True, confirm_token=tok)
    assert out.get("needsConfirmation") is True and _exists(client, src)


def test_a_made_up_token_is_refused(rest):
    client, make = rest
    keep, src = make("Tape"), make("Tape copy")
    mcp_server.merge_duplicate_items(keep, src)
    out = mcp_server.merge_duplicate_items(keep, src, confirm=True, confirm_token="guess")
    assert out.get("needsConfirmation") is True and _exists(client, src)


def test_undo_merge_is_registered_and_is_a_write_tool():
    tools = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert {"merge_duplicate_items", "undo_merge"} <= tools
    assert "undo_merge" not in mcp_server.READ_TOOLS
    assert "merge_duplicate_items" not in mcp_server.READ_TOOLS


def test_preview_names_a_date_the_keepers_own_overrides(rest):
    """The keeper's expiry and warranty dates win like its text fields, so a
    differing date on the duplicate is named as lost; a date the keeper lacks
    is carried over by the merge, so it is not."""
    _client, make = rest
    keep = make("Milk", expiresOn="2026-12-30")
    src = make("Milk (dup)", expiresOn="2026-12-28", warrantyExpires="2027-06-30")
    preview = mcp_server.merge_duplicate_items(keep, src)
    assert set(preview["willLose"]) == {"expiresOn"}
    assert preview["willLose"]["expiresOn"].startswith("2026-12-28")
