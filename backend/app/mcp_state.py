"""Why the MCP sidecar is not serving, as a small file the app can read.

The sidecar is a separate process that refuses to start in a few unsafe
configurations; that used to be visible only in the container log. It records
a machine-readable CODE here (never its message or any exception text), the
app maps the code to curated wording, and a successful start clears it.
"""
from __future__ import annotations

import json
import os
import tempfile
from enum import Enum

_FILENAME = ".mcp_state.json"


class Refusal(str, Enum):
    PORT_PUBLISHED = "port_published"          # add-on: 7766 mapped, nothing protects it
    KEYLESS_BIND = "keyless_bind"              # standalone: non-loopback, keyless, auth on
    EXTERNAL_NEEDS_KEY = "external_needs_key"  # expose_external on, no MCP key minted
    KEY_CHECK_FAILED = "key_check_failed"      # could not verify that an MCP key exists


# Curated copy: (what happened, the exact fix). Keyed by code; nothing here
# ever comes from the sidecar's own text.
_COPY = {
    Refusal.PORT_PUBLISHED: (
        "Port {port} is published in the add-on's Network tab, but MCP does not need "
        "a key. MCP did not start, because your whole network can reach that port.",
        "Turn on mcp_expose_external and create an MCP API key, turn on "
        "mcp_require_key, or clear port {port} in the add-on's Network tab. "
        "Then restart the add-on."),
    Refusal.KEYLESS_BIND: (
        "Sign-in is on, but MCP accepts requests without a key on a network "
        "address. MCP did not start, because any client there can act as the owner.",
        "Unset HBOX_MCP_KEY_REQUIRED (it then follows sign-in), set "
        "HBOX_MCP_SERVER_TOKEN, or set HBOX_MCP_HOST=127.0.0.1. Then restart."),
    Refusal.EXTERNAL_NEEDS_KEY: (
        "MCP did not start. mcp_expose_external is on, but there is no MCP API key.",
        "Create an API key with scope MCP below, then restart the add-on."),
    Refusal.KEY_CHECK_FAILED: (
        "MCP could not check whether an MCP API key exists, so it did not start.",
        "Find the cause in the add-on log, then restart the add-on."),
}

# The same fixes for an app that does not run as an add-on: it has no add-on log
# and no add-on options.
_STANDALONE_COPY = {
    Refusal.EXTERNAL_NEEDS_KEY: (
        "MCP did not start. HBOX_MCP_EXPOSE_EXTERNAL is on, but there is no MCP API key.",
        "Create an API key with scope MCP below, then restart the container or "
        "mcp_server.py."),
    Refusal.KEY_CHECK_FAILED: (
        _COPY[Refusal.KEY_CHECK_FAILED][0],
        "Find the cause in the server log, then restart the container or mcp_server.py."),
}


def _path(data_dir: str) -> str:
    return os.path.join(data_dir, _FILENAME)


def record_refusal(data_dir: str, code: Refusal) -> None:
    """Atomically write the 0600 state file. Best effort: raises OSError only
    to the caller, which logs and carries on (the refusal itself still stands)."""
    os.makedirs(data_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".mcp_state-", dir=data_dir)  # created 0600
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump({"refusal": Refusal(code).value}, fh)
        os.replace(tmp, _path(data_dir))
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def clear(data_dir: str) -> None:
    try:
        os.remove(_path(data_dir))
    except FileNotFoundError:
        pass


def read_refusal(data_dir: str) -> Refusal | None:
    """The recorded code, or None when absent or unreadable/unknown."""
    try:
        with open(_path(data_dir)) as fh:
            return Refusal(json.load(fh).get("refusal"))
    except (OSError, ValueError, AttributeError):
        return None


def describe(code: Refusal, port: int = 7766, *, addon: bool = True) -> dict:
    copy = _COPY[code] if addon else _STANDALONE_COPY.get(code, _COPY[code])
    what, fix = (t.replace("{port}", str(port)) for t in copy)
    return {"code": code.value, "message": what, "fix": fix}
