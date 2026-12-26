"""The MCP tool catalog: titles, families, hints and docs all come from one
registry, and the read-only hint is the guard's read-key allowlist. Plus the
argument aliases and the small tool fixes that make a model's first call work.

A client decides what to show, what to confirm and what a read-only key is for
from these hints, so a hint that disagrees with what the guard enforces is a
lie in one direction (a "read-only" tool that writes) or a broken promise in
the other.
"""
import asyncio
import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

import mcp_server


def _tools():
    return asyncio.run(mcp_server.mcp.list_tools())


def _domain_names():
    return {n for n, m in mcp_server.TOOL_CATALOG.items()
            if m.group != mcp_server.DEBUG_GROUP}


# ---- registry ---------------------------------------------------------------

def test_registry_and_catalog_list_the_same_tools():
    assert {t.name for t in _tools()} == _domain_names()
    assert len(_domain_names()) == 26


def test_no_tool_or_argument_was_renamed_or_removed():
    """Assist setups and read-only key allowlists depend on these names. New
    optional arguments may be added; nothing listed here may disappear."""
    contract = {
        "where_is": ["query"],
        "search_inventory": ["query"],
        "get_item": ["name_or_id"],
        "get_bin_contents": ["name"],
        "get_location_contents": ["name"],
        "add_item_placement": ["name_or_id", "to_bin", "to_location", "quantity"],
        "list_checkouts": [],
        "whats_running_low": [],
        "merge_duplicate_items": ["keep_name_or_id", "source_name_or_id", "confirm",
                                  "confirm_token"],
        "undo_merge": ["undo"],
        "check_out_item": ["name", "person", "due"],
        "check_in_item": ["name"],
        "update_item": ["name_or_id", "name", "description", "quantity", "notes",
                        "manufacturer"],
        "move_item": ["name_or_id", "to_bin", "to_location"],
        "set_checkout_details": ["name_or_id", "person", "due"],
        "hide_item": ["name_or_id"],
        "unhide_items": ["phrase"],
        "lock_items": [],
        "list_hidden": [],
        "suggest_placement": ["item", "labels"],
        "inventory_statistics": [],
        "inventory_value": [],
        "warranties_expiring": [],
        "maintenance_due": [],
        "items_expiring": [],
        "describe_item": ["name_or_id"],
    }
    served = {t.name: t.inputSchema.get("properties", {}) for t in _tools()}
    assert set(served) == set(contract)
    for name, args in contract.items():
        assert set(args) <= set(served[name]), name


def test_a_tool_missing_from_the_catalog_cannot_be_registered():
    def brand_new_tool() -> str:
        """Does something."""
        return ""

    with pytest.raises(KeyError):
        mcp_server._tool(brand_new_tool)


# ---- read-only hint == the guard's allowlist ---------------------------------

def test_read_only_hint_is_exactly_the_read_key_allowlist():
    hinted = {t.name for t in _tools() if t.annotations.readOnlyHint}
    assert hinted == set(mcp_server.READ_TOOLS)
    assert set(mcp_server.READ_TOOLS) <= _domain_names()  # no stale allowlist entry


def test_the_read_key_allowlist_only_changes_on_purpose():
    """The hint follows READ_TOOLS, so adding a write tool to that set would
    make the hint and the guard agree on the wrong answer. Pin the set: a tool
    becomes callable by read-only keys only by editing this list too."""
    assert mcp_server.READ_TOOLS == {
        "where_is", "search_inventory", "get_item", "get_bin_contents",
        "get_location_contents", "list_checkouts", "suggest_placement",
        "inventory_statistics", "inventory_value", "warranties_expiring",
        "maintenance_due", "whats_running_low", "items_expiring",
    }


def test_every_hint_is_declared():
    """Home Assistant takes a hint that is left out as the least safe value
    (destructive, open-world), so none may be omitted."""
    for t in _tools():
        a = t.annotations
        for hint in (a.readOnlyHint, a.destructiveHint, a.idempotentHint, a.openWorldHint):
            assert isinstance(hint, bool), t.name
        if a.readOnlyHint:
            assert a.destructiveHint is False and a.idempotentHint is True, t.name
    by_name = {t.name: t.annotations for t in _tools()}
    assert by_name["merge_duplicate_items"].destructiveHint is True
    assert by_name["update_item"].destructiveHint is True
    assert [n for n, a in by_name.items() if a.openWorldHint] == ["describe_item"]


def _mint_read_key(auth_client):
    return auth_client.post(
        "/api/v1/tokens", json={"name": "ro", "scope": "mcp", "access": "read"}
    ).get_json()["token"]


def _guard_status(raw_key, tool):
    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    guard = mcp_server._guard(downstream, "")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": {}}}).encode()
    sent, state = [], {"done": False}

    async def send(m):
        sent.append(m)

    async def receive():
        if not state["done"]:
            state["done"] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    scope = {"type": "http", "method": "POST", "path": "/messages/",
             "headers": [(b"authorization", f"Bearer {raw_key}".encode())]}
    asyncio.run(guard(scope, receive, send))
    return sent[0]["status"]


def test_the_guard_enforces_what_the_hints_advertise(app, auth_client, monkeypatch):
    """Tool by tool, against the real guard: a read-only key gets through to
    exactly the tools hinted read-only and is refused (403) on all the rest."""
    monkeypatch.setattr(mcp_server, "_app", app)
    key = _mint_read_key(auth_client)
    for t in _tools():
        expected = 200 if t.annotations.readOnlyHint else 403
        assert _guard_status(key, t.name) == expected, t.name


# ---- titles, families, descriptions ------------------------------------------

def test_every_tool_has_a_title_a_family_and_a_description():
    for t in _tools():
        meta = mcp_server.TOOL_CATALOG[t.name]
        assert meta.group in mcp_server.GROUPS, t.name
        assert meta.title and t.title == f"{meta.group}: {meta.title}", t.name
        assert t.annotations.title == t.title, t.name
        assert t.description.startswith(f"[{meta.group}] "), t.name
        purpose = t.description.splitlines()[0]
        assert purpose.endswith(".") and 30 <= len(purpose) <= 220, (t.name, purpose)
        # Every client pays for these on every request: keep them short.
        assert len(t.description) <= 800, (t.name, len(t.description))


def test_every_family_has_tools_and_titles_are_unique():
    groups = [mcp_server.TOOL_CATALOG[n].group for n in _domain_names()]
    assert set(groups) == set(mcp_server.GROUPS)
    titles = [t.title for t in _tools()]
    assert len(titles) == len(set(titles))


def test_tools_that_resolve_a_name_say_what_happens_when_it_is_ambiguous():
    for t in _tools():
        src = mcp_server.__dict__[t.name].__code__.co_names
        if "_resolve" in src:
            assert "mbiguous name" in t.description, t.name


def test_server_instructions_index_every_tool_once_and_cover_the_rules():
    text = mcp_server.mcp.instructions
    index = text.split("Tool families", 1)[1]
    listed = [name for line in index.splitlines() if line.startswith("- ")
              for name in line.split(": ", 1)[1].split(", ")]
    assert sorted(listed) == sorted(_domain_names())
    for group in mcp_server.GROUPS:
        assert f"- {group}: " in index
    for rule in ("candidates", "confirmToken", "passphrase", "hidden items"):
        assert rule in text
    for name in mcp_server.DEBUG_TOOLS:
        assert name not in text


def test_debug_tools_are_cataloged_and_hinted_read_only(monkeypatch):
    debug = {n for n, m in mcp_server.TOOL_CATALOG.items()
             if m.group == mcp_server.DEBUG_GROUP}
    assert debug == set(mcp_server.DEBUG_TOOLS)
    # Register onto a throwaway server: the real one must not grow debug tools.
    scratch = FastMCP("scratch")
    monkeypatch.setattr(mcp_server, "mcp", scratch)
    mcp_server._register_debug_tools()
    tools = asyncio.run(scratch.list_tools())
    assert {t.name for t in tools} == debug
    for t in tools:
        assert t.title.startswith("Debug: ") and t.description.startswith("[Debug] ")
        assert t.annotations.readOnlyHint is True


# ---- argument aliases ----------------------------------------------------------

def _stub_rest(monkeypatch, item=None):
    """Canned REST: /resolve finds ``item``; writes are recorded, not sent."""
    calls = []

    def fake_get(path, params=None):
        calls.append(("GET", path, params))
        if path == "/resolve":
            return {"confidence": "high", "match": item} if item else {"confidence": "none"}
        if path == "/labels":
            return [{"id": "lbl-1", "name": "Cables"}, {"id": "lbl-2", "name": "Tools"}]
        if path == "/items/suggest-placement":
            return {"suggestions": []}
        if path == "/checkouts":
            return {"items": []}
        raise AssertionError(f"unexpected GET {path}")

    def fake_write(path, json=None):
        calls.append(("WRITE", path, json))
        return {}

    monkeypatch.setattr(mcp_server, "_get", fake_get)
    monkeypatch.setattr(mcp_server, "_post", fake_write)
    monkeypatch.setattr(mcp_server, "_patch", fake_write)
    return calls


def _call(name, args):
    return asyncio.run(mcp_server.mcp.call_tool(name, args))


@pytest.mark.parametrize("tool,alias", [
    ("check_out_item", "name_or_id"), ("check_out_item", "item"),
    ("check_in_item", "name_or_id"),
    ("get_item", "name"), ("move_item", "name"), ("hide_item", "item"),
    ("get_bin_contents", "name_or_id"), ("get_bin_contents", "bin"),
    ("get_location_contents", "location"),
    ("where_is", "q"), ("search_inventory", "q"), ("suggest_placement", "name"),
])
def test_another_tools_spelling_of_the_argument_is_accepted(monkeypatch, tool, alias):
    """A model that carries `name_or_id` over to check_out_item (which calls it
    `name`) used to get a validation error and give up."""
    asked = []

    def fake_get(path, params=None):
        asked.append(params or {})
        return {"confidence": "none", "results": [], "suggestions": []}

    monkeypatch.setattr(mcp_server, "_get", fake_get)
    _call(tool, {alias: "ladder"})
    assert any("ladder" in params.values() for params in asked), asked


def test_aliases_are_not_advertised():
    served = {t.name: t.inputSchema for t in _tools()}
    assert set(served["check_out_item"]["properties"]) == {"name", "person", "due"}
    assert served["check_out_item"]["required"] == ["name"]
    assert set(served["get_item"]["properties"]) == {"name_or_id"}
    assert served["get_item"]["required"] == ["name_or_id"]


# ---- effectiveness fixes -----------------------------------------------------

def _rest_answers(monkeypatch, status):
    client = httpx.Client(base_url="http://127.0.0.1:7745/api/v1",
                          transport=httpx.MockTransport(
                              lambda req: httpx.Response(status, json={"error": "x"})))
    monkeypatch.setattr(mcp_server, "_HTTP", client)
    monkeypatch.setattr(mcp_server, "_BARE_TOKEN", "")


@pytest.mark.parametrize("status", [401, 403, 500])
def test_a_refused_or_failed_lookup_is_not_reported_as_no_match(monkeypatch, status):
    _rest_answers(monkeypatch, status)
    with pytest.raises(httpx.HTTPStatusError):
        mcp_server._resolve("drill")
    with pytest.raises(Exception) as info:
        _call("get_item", {"name_or_id": "drill"})
    assert str(status) in str(info.value) and "No item matching" not in str(info.value)


@pytest.mark.parametrize("status", [400, 404])
def test_an_unknown_name_is_still_no_match(monkeypatch, status):
    _rest_answers(monkeypatch, status)
    assert mcp_server._resolve("drill") == (None, [])
    assert "search_inventory" in mcp_server.get_item(name_or_id="drill")["error"]


@pytest.mark.parametrize("tool,ref", [("check_out_item", "name"),
                                      ("set_checkout_details", "name_or_id")])
def test_a_due_date_that_cannot_be_stored_is_refused_not_dropped(monkeypatch, tool, ref):
    """REST stores an unparseable date as "no due date" and returns 200, so the
    tool used to answer "Checked out ..." having silently lost the date."""
    calls = _stub_rest(monkeypatch, {"id": "i1", "name": "Ladder", "checkedOut":
                                     tool == "set_checkout_details"})
    out = mcp_server.__dict__[tool](**{ref: "Ladder", "due": "next friday"})
    assert "YYYY-MM-DD" in out and "Nothing was changed" in out
    assert not [c for c in calls if c[0] == "WRITE"]

    out = mcp_server.__dict__[tool](**{ref: "Ladder", "due": "2026-01-31"})
    writes = [c for c in calls if c[0] == "WRITE"]
    assert len(writes) == 1 and writes[0][2]["due"] == "2026-01-31"
    assert "due 2026-01-31" in out


def test_suggest_placement_turns_label_names_into_ids(monkeypatch):
    """REST matches label IDS; a model only ever knows the names."""
    calls = _stub_rest(monkeypatch)
    mcp_server.suggest_placement(item="phone charger", labels="cables, Tools,unknown")
    params = next(p for _m, path, p in calls if path == "/items/suggest-placement")
    assert params == {"name": "phone charger", "labels": "lbl-1,lbl-2,unknown"}


def test_contents_carry_ids_location_and_a_count_and_honour_limit(monkeypatch):
    bin_row = {"id": "b1", "name": "Camping tote", "location": {"name": "Garage"},
               "items": [{"id": f"i{n}", "name": f"Thing {n}", "quantityHere": n}
                         for n in range(5)]}
    monkeypatch.setattr(mcp_server, "_get",
                        lambda path, params=None: {"confidence": "high", "match": bin_row})
    full = mcp_server.get_bin_contents(name="Camping tote")
    assert full["location"] == "Garage" and full["id"] == "b1" and full["itemCount"] == 5
    assert len(full["items"]) == 5 and full["items"][0] == {
        "id": "i0", "name": "Thing 0", "quantity": 0}
    capped = mcp_server.get_bin_contents(name="Camping tote", limit=2)
    assert len(capped["items"]) == 2 and capped["itemCount"] == 5


def test_list_checkouts_says_when_things_are_due(monkeypatch):
    seen = {}

    def fake_get(path, params=None):
        seen["params"] = params
        return {"items": [{"id": "i1", "name": "Ladder", "checkedOutTo": "Sam",
                           "checkedOutAt": "2026-01-01T00:00:00Z",
                           "checkoutDue": "2026-01-31T00:00:00Z",
                           "overdue": False, "dueSoon": True}]}
    monkeypatch.setattr(mcp_server, "_get", fake_get)
    assert mcp_server.list_checkouts() == [{
        "id": "i1", "name": "Ladder", "to": "Sam", "since": "2026-01-01T00:00:00Z",
        "due": "2026-01-31T00:00:00Z", "overdue": False, "dueSoon": True}]
    assert seen["params"] is None
    mcp_server.list_checkouts(limit=3)
    assert seen["params"] == {"limit": 3}


def test_where_is_says_when_there_are_more_matches(monkeypatch):
    rows = [{"type": "item", "name": f"Drill {n}", "where": "Garage"} for n in range(8)]
    monkeypatch.setattr(mcp_server, "_get", lambda path, params=None: {"results": rows})
    out = mcp_server.where_is(query="drill")
    assert out.count("Garage") == 5 and "+3 more" in out and "search_inventory" in out
