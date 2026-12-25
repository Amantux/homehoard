"""HH-01: duplicate Authorization headers must not let a keyed MCP caller act as
the integration token.

The guard used to authenticate the LAST Authorization header (dict() of the ASGI
header list) while the REST relay read the FIRST (Starlette Request.headers).
"Bearer x" followed by a real key therefore passed the guard and was relayed
with no acting key, so REST ran the call as the integration token's household.

These drive the REAL guard + FastMCP sse_app under uvicorn against the real
Flask app on loopback, with two households.
"""
import json
import socket
import threading
import time
import types

import httpx
import pytest

import mcp_server
from app.extensions import db
from app.integration_token import ensure_integration_token

uvicorn = pytest.importorskip("uvicorn")
from werkzeug.serving import make_server  # noqa: E402


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _user(app, email):
    c = app.test_client()
    c.post("/api/v1/users/register",
           json={"email": email, "password": "password", "name": email})
    tok = c.post("/api/v1/users/login",
                 json={"username": email, "password": "password"}).get_json()["token"]
    c.environ_base["HTTP_AUTHORIZATION"] = tok
    return c


@pytest.fixture()
def live(app, monkeypatch):
    integ = ensure_integration_token(app)
    from app.models import ApiToken, Item, hash_token
    with app.app_context():
        rec = db.session.query(ApiToken).filter_by(token_hash=hash_token(integ)).first()
        db.session.add(Item(name="FOUNDING-SECRET", group_id=rec.group_id))
        db.session.commit()
    b = _user(app, "b@b.com")
    assert b.post("/api/v1/items", json={"name": "Bravo saw"}).status_code == 201
    key_ro = b.post("/api/v1/tokens", json={"name": "ro", "scope": "mcp",
                                            "access": "read"}).get_json()["token"]

    rest_port, mcp_port = _free_port(), _free_port()
    srv = make_server("127.0.0.1", rest_port, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{rest_port}/api/v1",
                          headers={"Authorization": f"Bearer {integ}"}, timeout=10)
    monkeypatch.setattr(mcp_server, "_BARE_TOKEN", integ)
    monkeypatch.setattr(mcp_server, "_HTTP", client)
    monkeypatch.setattr(mcp_server, "_app", app)
    monkeypatch.setattr(mcp_server, "_expose_external", lambda: True)
    asgi = mcp_server._guard(mcp_server.mcp.sse_app(), "")
    server = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=mcp_port,
                                           log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield types.SimpleNamespace(base=f"http://127.0.0.1:{mcp_port}", key_ro=key_ro)
    server.should_exit = True
    srv.shutdown()
    client.close()


def _search(base, sse_headers, post_headers):
    """Open an SSE session, call search_inventory; (post_status, result_text)."""
    with httpx.Client(timeout=15) as c:
        with c.stream("GET", base + "/sse", headers=sse_headers) as s:
            if s.status_code != 200:
                return s.status_code, ""
            lines = s.iter_lines()
            endpoint = next(ln[5:].strip() for ln in lines if ln.startswith("data:"))

            def post(msg):
                return c.post(base + endpoint, content=json.dumps(msg),
                              headers=post_headers + [("content-type", "application/json")]
                              ).status_code
            post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "t", "version": "0"}}})
            post({"jsonrpc": "2.0", "method": "notifications/initialized"})
            status = post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                           "params": {"name": "search_inventory",
                                      "arguments": {"query": ""}}})
            if status >= 300:
                return status, ""
            for ln in lines:
                if ln.startswith("data:") and '"id":2' in ln:
                    return status, ln
    return status, ""


def _auth(v):
    return ("authorization", v)


def test_control_single_key_sees_only_its_household(live):
    hdr = [_auth(f"Bearer {live.key_ro}")]
    status, out = _search(live.base, hdr, hdr)
    assert status < 300
    assert "Bravo saw" in out and "FOUNDING-SECRET" not in out


@pytest.mark.parametrize("order", ["junk-first", "key-first"])
def test_duplicate_authorization_is_refused_in_both_orders(live, order):
    good = _auth(f"Bearer {live.key_ro}")
    junk = _auth("Bearer x")
    dup = [junk, good] if order == "junk-first" else [good, junk]
    single = [good]
    # Duplicate on the message POST (where the tool call is authorised):
    status, out = _search(live.base, single, dup)
    assert status == 400, out
    assert "FOUNDING-SECRET" not in out
    # Duplicate on the SSE GET too: refused before a session exists.
    status, out = _search(live.base, dup, dup)
    assert status == 400
    assert "FOUNDING-SECRET" not in out


def test_relay_without_guard_marker_fails_closed(monkeypatch):
    """A tool call whose request never passed the guard must not act as the
    integration token (the old fallback to {})."""
    monkeypatch.setattr(mcp_server, "_BARE_TOKEN", "hh_integration")
    req = types.SimpleNamespace(scope={"headers": []})
    rc = types.SimpleNamespace(request=req)
    monkeypatch.setattr(mcp_server.mcp, "get_context",
                        lambda: types.SimpleNamespace(request_context=rc))
    with pytest.raises(RuntimeError):
        mcp_server._caller_headers()
