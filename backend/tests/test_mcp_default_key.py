"""HH-02 (MCP half): with authentication on, MCP requires a key by default, a
standalone non-loopback keyless bind refuses to start, and an add-on whose MCP
port is published without mcp_expose_external refuses to serve."""
import asyncio
import json

import pytest

import mcp_server
from app.settings import load_settings


def _settings(env=None, ha=None):
    return load_settings(env=env or {}, ha_options=ha or {})


# ---- (a) the effective default --------------------------------------------

def test_unset_follows_auth_enabled():
    assert _settings().mcp_key_required is True                      # auth on
    assert _settings({"HBOX_DISABLE_AUTH": "true"}).mcp_key_required is False


@pytest.mark.parametrize("value,expected", [("false", False), ("true", True)])
def test_explicit_env_value_wins(value, expected):
    s = _settings({"HBOX_MCP_KEY_REQUIRED": value})
    assert s.mcp_key_required is expected
    s = _settings({"HBOX_MCP_KEY_REQUIRED": value, "HBOX_DISABLE_AUTH": "true"})
    assert s.mcp_key_required is expected


def test_explicit_addon_option_wins():
    # The add-on always writes mcp_require_key into options.json, so an add-on
    # keeps exactly what its Configuration tab says.
    s = _settings(ha={"disable_auth": False, "mcp_require_key": False})
    assert s.mcp_key_required is False
    s = _settings(ha={"disable_auth": True, "mcp_require_key": True})
    assert s.mcp_key_required is True


def _drive_keyless_tool_call():
    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "where_is", "arguments": {}}}).encode()
    state, sent = {"done": False}, []

    async def receive():
        if not state["done"]:
            state["done"] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "method": "POST", "path": "/messages/", "headers": []}
    asyncio.run(mcp_server._guard(downstream, "")(scope, receive, send))
    return sent[0]["status"]


def test_sidecar_with_auth_on_and_no_key_is_401(app, monkeypatch):
    # Real _require_key, resolved from settings: nothing monkeypatched but the
    # settings object itself.
    monkeypatch.setattr(mcp_server, "_app", app)
    monkeypatch.setattr(mcp_server, "_SETTINGS", _settings())
    monkeypatch.setattr(mcp_server, "_expose_external", lambda: False)
    assert _drive_keyless_tool_call() == 401


def test_sidecar_with_auth_off_stays_open(app, monkeypatch):
    # The default add-on config (disable_auth: true) keeps working keyless.
    monkeypatch.setattr(mcp_server, "_app", app)
    monkeypatch.setattr(mcp_server, "_SETTINGS", _settings({"HBOX_DISABLE_AUTH": "true"}))
    monkeypatch.setattr(mcp_server, "_expose_external", lambda: False)
    assert _drive_keyless_tool_call() == 200


# ---- (b) standalone non-loopback keyless bind -------------------------------

_OPEN = dict(under_supervisor=False, auth_disabled=False, require_key=False,
             external=False, server_token="")


def test_refuses_keyless_non_loopback_bind_with_auth_on():
    assert mcp_server._keyless_bind_refusal("0.0.0.0", **_OPEN)


@pytest.mark.parametrize("change", [
    {"under_supervisor": True}, {"auth_disabled": True}, {"require_key": True},
    {"external": True}, {"server_token": "s3cr3t"},
])
def test_bind_allowed_when_something_protects_it(change):
    assert mcp_server._keyless_bind_refusal("0.0.0.0", **{**_OPEN, **change}) is None


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "[::1]"])
def test_loopback_bind_is_allowed(host):
    assert mcp_server._keyless_bind_refusal(host, **_OPEN) is None


# ---- (c) add-on with the MCP port published --------------------------------

_HM = dict(external=False, require_key=False, server_token="")


def test_refuses_when_port_is_host_mapped_without_expose_external():
    assert mcp_server._host_mapped_refusal({"7766/tcp": 7766, "7745/tcp": None},
                                           7766, **_HM)


@pytest.mark.parametrize("network", [None, {}, {"7766/tcp": None}, {"7745/tcp": 8080}])
def test_unmapped_or_unknown_network_is_allowed(network):
    assert mcp_server._host_mapped_refusal(network, 7766, **_HM) is None


@pytest.mark.parametrize("change", [{"external": True}, {"require_key": True},
                                    {"server_token": "s3cr3t"}])
def test_mapped_port_allowed_when_never_open(change):
    assert mcp_server._host_mapped_refusal({"7766/tcp": 7766}, 7766,
                                           **{**_HM, **change}) is None


def test_supervisor_failure_logs_and_continues(monkeypatch, capsys):
    import urllib.request
    monkeypatch.setenv("SUPERVISOR_TOKEN", "t")

    def boom(*a, **k):
        raise OSError("connection refused to http://supervisor")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert mcp_server._supervisor_network() is None
    err = capsys.readouterr().err
    assert "could not read" in err and "connection refused" not in err


def test_supervisor_network_is_read(monkeypatch):
    import io
    import urllib.request
    monkeypatch.setenv("SUPERVISOR_TOKEN", "t")
    payload = json.dumps({"data": {"network": {"7766/tcp": 17766}}}).encode()

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp(payload))
    assert mcp_server._supervisor_network() == {"7766/tcp": 17766}


# ---- the shipped add-on defaults keep Assist working with no setup ---------

def _shipped_addon_option_values():
    """`options:` from homehoard/config.yaml as raw strings (hand-parsed: PyYAML
    is not in backend/requirements.txt)."""
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "..", "homehoard", "config.yaml")
    out, inside = {}, False
    with open(path) as fh:
        for line in fh:
            if line.startswith("options:"):
                inside = True
                continue
            if inside:
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                if not line.startswith((" ", "\t")):
                    break
                k, v = line.strip().split(":", 1)
                out[k.strip()] = v.strip().strip('"')
    return out


def test_shipped_addon_defaults_serve_mcp_without_a_key(monkeypatch):
    """A fresh add-on install must answer Home Assistant's MCP client with no
    key: nothing hands that client one, so requiring it would break Assist."""
    raw = _shipped_addon_option_values()
    opts = {k: {"true": True, "false": False}.get(v, v) for k, v in raw.items()}
    s = _settings(ha=opts)
    assert opts["enable_mcp"] is True
    assert s.mcp_key_required is False
    # ...and the real guard, resolved from those settings, lets a keyless tool
    # call through (mutation check: flip mcp_require_key in config.yaml -> 401).
    monkeypatch.setattr(mcp_server, "_SETTINGS", s)
    monkeypatch.setattr(mcp_server, "_expose_external", lambda: False)
    assert _drive_keyless_tool_call() == 200
