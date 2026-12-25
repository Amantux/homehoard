"""HH-24: an MCP tool error carries the REST status and a curated message,
never the internal REST URL (host, port, path) httpx puts in its own text."""
import asyncio

import httpx
import pytest

import mcp_server

_BASE = "http://127.0.0.1:7745/api/v1"


@pytest.fixture()
def failing_rest(monkeypatch):
    def respond(status):
        client = httpx.Client(base_url=_BASE, transport=httpx.MockTransport(
            lambda req: httpx.Response(status, json={"error": "x"})))
        monkeypatch.setattr(mcp_server, "_HTTP", client)
        monkeypatch.setattr(mcp_server, "_BARE_TOKEN", "")
    return respond


@pytest.mark.parametrize("status", [403, 404, 500, 503])
def test_tool_error_has_status_but_no_url(failing_rest, status):
    failing_rest(status)
    with pytest.raises(Exception) as info:   # what FastMCP turns into the client's error
        asyncio.run(mcp_server.mcp.call_tool("list_checkouts", {}))
    text = str(info.value)
    assert str(status) in text
    for leak in ("127.0.0.1", "7745", "/api/v1", "/checkouts", "http://"):
        assert leak not in text


def test_rest_error_is_still_an_http_status_error(failing_rest):
    # Existing `except httpx.HTTPStatusError` branches keep handling it.
    failing_rest(409)
    with pytest.raises(httpx.HTTPStatusError) as info:
        mcp_server._get("/checkouts")
    assert info.value.response.status_code == 409
