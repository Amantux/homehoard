"""The MCP sidecar records WHY it refused to start; the owner's settings page
reads it back as a curated code + message (never the sidecar's own text)."""
import os
import socket
import stat
import subprocess
import sys
import time

import pytest

import mcp_server
from app import mcp_state
from app.extensions import db
from app.mcp_state import Refusal
from app.models import User

H = "/api/v1"
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---- state file -----------------------------------------------------------

def test_record_is_0600_atomic_and_clearable(tmp_path):
    mcp_state.record_refusal(str(tmp_path), Refusal.PORT_PUBLISHED)
    p = tmp_path / ".mcp_state.json"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert [f.name for f in tmp_path.iterdir()] == [".mcp_state.json"]  # no temp left
    assert mcp_state.read_refusal(str(tmp_path)) is Refusal.PORT_PUBLISHED
    mcp_state.clear(str(tmp_path))
    mcp_state.clear(str(tmp_path))  # idempotent
    assert mcp_state.read_refusal(str(tmp_path)) is None


@pytest.mark.parametrize("junk", ["", "not json", '{"refusal": "rm -rf"}', "[1]", "null"])
def test_unreadable_or_unknown_state_is_ignored(tmp_path, junk):
    (tmp_path / ".mcp_state.json").write_text(junk)
    assert mcp_state.read_refusal(str(tmp_path)) is None


def test_every_code_has_curated_copy():
    for code in Refusal:
        d = mcp_state.describe(code)
        assert d["code"] == code.value and d["message"] and d["fix"]


def test_refuse_records_code_and_exits(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "_SETTINGS", type("S", (), {"data_dir": str(tmp_path)})())
    with pytest.raises(SystemExit) as e:
        mcp_server._refuse(Refusal.PORT_PUBLISHED, "ERROR: x")
    assert e.value.code == 1
    assert mcp_state.read_refusal(str(tmp_path)) is Refusal.PORT_PUBLISHED


# ---- the real sidecar entrypoint (subprocess) ------------------------------

def _run_sidecar(tmp_path, **env):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("HBOX_", "SUPERVISOR"))}
    e.update({"HBOX_DATA_DIR": str(tmp_path), "HBOX_SECRET_KEY": "k" * 40,
              "HBOX_MCP_PORT": str(_free_port()), **env})
    return subprocess.Popen([sys.executable, "mcp_server.py"], cwd=BACKEND, env=e,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def test_sidecar_refusal_is_recorded_and_start_clears_it(tmp_path):
    # Auth on + keyless + non-loopback + not under the Supervisor: refuses.
    p = _run_sidecar(tmp_path, HBOX_MCP_HOST="0.0.0.0", HBOX_MCP_KEY_REQUIRED="false")
    assert p.wait(timeout=60) == 1
    assert mcp_state.read_refusal(str(tmp_path)) is Refusal.KEYLESS_BIND
    # Fixed config (loopback bind): it starts, and the stale code is cleared.
    p = _run_sidecar(tmp_path, HBOX_MCP_HOST="127.0.0.1", HBOX_MCP_KEY_REQUIRED="false")
    try:
        for _ in range(240):
            if mcp_state.read_refusal(str(tmp_path)) is None or p.poll() is not None:
                break
            time.sleep(0.25)
        assert p.poll() is None, p.stderr.read()
        assert mcp_state.read_refusal(str(tmp_path)) is None
    finally:
        p.terminate()
        p.wait(timeout=10)


# ---- endpoint ---------------------------------------------------------------

def _settings(app, **kw):
    for k, v in kw.items():
        app.config["SETTINGS"].values[k] = v


def test_status_requires_sign_in(client):
    assert client.get(f"{H}/mcp/status").status_code == 401


def test_status_is_owner_only(auth_client, app):
    with app.app_context():
        db.session.query(User).first().is_owner = False
        db.session.commit()
    assert auth_client.get(f"{H}/mcp/status").status_code == 403


def test_status_disabled(auth_client, app):
    _settings(app, MCP_ENABLED=False)
    body = auth_client.get(f"{H}/mcp/status").get_json()
    assert body["enabled"] is False and body["running"] is False and body["refusal"] is None


def test_status_down_with_curated_reason(auth_client, app, tmp_path):
    _settings(app, MCP_ENABLED=True, MCP_PORT=_free_port())
    mcp_state.record_refusal(app.config["DATA_DIR"], Refusal.PORT_PUBLISHED)
    body = auth_client.get(f"{H}/mcp/status").get_json()
    assert body["enabled"] and not body["running"]
    r = body["refusal"]
    assert r["code"] == "port_published"
    assert "mcp_expose_external" in r["fix"] and "restart" in r["fix"]


@pytest.mark.parametrize("code", [Refusal.KEY_CHECK_FAILED, Refusal.EXTERNAL_NEEDS_KEY,
                                  Refusal.KEYLESS_BIND])
def test_status_wording_fits_how_the_app_runs(auth_client, app, code):
    _settings(app, MCP_ENABLED=True, MCP_PORT=_free_port())
    mcp_state.record_refusal(app.config["DATA_DIR"], code)
    app.config["UNDER_SUPERVISOR"] = False
    body = auth_client.get(f"{H}/mcp/status").get_json()
    assert body["addon"] is False
    assert "add-on" not in body["refusal"]["message"] + body["refusal"]["fix"]
    app.config["UNDER_SUPERVISOR"] = True
    body = auth_client.get(f"{H}/mcp/status").get_json()
    assert body["addon"] is True
    if code is not Refusal.KEYLESS_BIND:  # standalone only
        assert "restart the add-on" in body["refusal"]["fix"]


def test_status_never_echoes_state_file_text(auth_client, app):
    _settings(app, MCP_ENABLED=True, MCP_PORT=_free_port())
    (open(os.path.join(app.config["DATA_DIR"], ".mcp_state.json"), "w")
     .write('{"refusal": "SECRET-DSN postgresql://u:p@h/db"}'))
    body = auth_client.get(f"{H}/mcp/status")
    assert body.get_json()["refusal"] is None
    assert "SECRET-DSN" not in body.get_data(as_text=True)


def test_status_running_ignores_a_stale_state_file(auth_client, app):
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        _settings(app, MCP_ENABLED=True, MCP_PORT=srv.getsockname()[1])
        mcp_state.record_refusal(app.config["DATA_DIR"], Refusal.PORT_PUBLISHED)
        body = auth_client.get(f"{H}/mcp/status").get_json()
    assert body["running"] is True and body["refusal"] is None
    assert isinstance(body["keyRequired"], bool)


def test_status_down_without_a_recorded_reason(auth_client, app):
    _settings(app, MCP_ENABLED=True, MCP_PORT=_free_port())
    body = auth_client.get(f"{H}/mcp/status").get_json()
    assert body["running"] is False and body["refusal"] is None


def test_status_key_required_matches_what_the_guard_enforces(auth_client, app):
    """mcp_server._guard demands a key whenever exposed externally and a token
    whenever one is set, whatever MCP_KEY_REQUIRED says."""
    _settings(app, MCP_ENABLED=True, MCP_KEY_REQUIRED=False, MCP_EXPOSE_EXTERNAL=False,
              MCP_SERVER_TOKEN="")
    app.config["SETTINGS"].sources["MCP_KEY_REQUIRED"] = "option"  # explicit, as the add-on ships it
    assert auth_client.get(f"{H}/mcp/status").get_json()["keyRequired"] is False
    _settings(app, MCP_EXPOSE_EXTERNAL=True)
    assert auth_client.get(f"{H}/mcp/status").get_json()["keyRequired"] is True
    _settings(app, MCP_EXPOSE_EXTERNAL=False, MCP_SERVER_TOKEN="tok")
    assert auth_client.get(f"{H}/mcp/status").get_json()["keyRequired"] is True


def test_refusal_copy_names_the_configured_port(auth_client, app):
    _settings(app, MCP_ENABLED=True, MCP_PORT=_free_port())
    port = app.config["SETTINGS"].MCP_PORT
    mcp_state.record_refusal(app.config["DATA_DIR"], Refusal.PORT_PUBLISHED)
    r = auth_client.get(f"{H}/mcp/status").get_json()["refusal"]
    assert f"Port {port} " in r["message"] and f"port {port} " in r["fix"]
    assert "7766" not in r["message"] + r["fix"]
