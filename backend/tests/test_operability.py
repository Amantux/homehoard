"""Production-operability: readiness vs liveness, SQLite durability pragmas,
an end-to-end backup → restore-verification round trip, the digest
dead-man's-switch heartbeat ping that fires on every dispatch_alerts exit,
and the heartbeat config (owner-only, redacted) + digest-sent report routes."""
import json
import logging
import os
import subprocess
import sys
from datetime import datetime, timedelta

from sqlalchemy import text

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Group, Item, User

_REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def test_status_is_liveness_only(client):
    # Liveness must not touch dependencies and always answers while the process
    # is up.
    r = client.get("/api/v1/status")
    assert r.status_code == 200
    assert r.get_json()["health"] is True


def test_ready_reports_dependencies_ok(client):
    r = client.get("/api/v1/ready")
    assert r.status_code == 200
    body = r.get_json()
    assert body["ready"] is True
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["storage"] == "ok"


def test_ready_returns_503_when_db_unavailable(client, monkeypatch):
    # Fault injection: the DB check raises → readiness must fail (503), not 200,
    # and must not leak a stack trace.
    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(db.session, "execute", boom)
    r = client.get("/api/v1/ready")
    assert r.status_code == 503
    body = r.get_json()
    assert body["ready"] is False
    assert body["checks"]["database"] == "error"
    assert "db down" not in r.get_data(as_text=True)  # no internals leaked


def test_diagnostics_requires_auth(client):
    # Login-gated so an anonymous caller can't probe AI-configured state.
    r = client.get("/api/v1/diagnostics")
    assert r.status_code == 401


def test_diagnostics_reports_coarse_facts(auth_client):
    r = auth_client.get("/api/v1/diagnostics")
    assert r.status_code == 200
    body = r.get_json()
    assert body["app"] == "HomeHoard"
    assert body["dbBackend"] == "sqlite"
    assert body["aiProvider"] in ("none", "ollama", "openai", "claude", "unknown")
    assert isinstance(body["mcpEnabled"], bool)


def test_diagnostics_leaks_no_secrets(auth_client, monkeypatch):
    # Even with a provider + keys configured, the report payload must never carry
    # a secret, base URL, or the DB URL — it seeds a PUBLIC GitHub issue.
    monkeypatch.setenv("HBOX_OPENAI_API_KEY", "sk-supersecret-value")
    monkeypatch.setenv("HBOX_OPENAI_BASE_URL", "http://192.168.9.9:1234/v1")
    monkeypatch.setenv("HBOX_DATABASE_URL", "postgresql://u:p@db/x")
    raw = auth_client.get("/api/v1/diagnostics").get_data(as_text=True)
    assert "sk-supersecret-value" not in raw
    assert "192.168.9.9" not in raw
    assert "postgresql://" not in raw


def test_sqlite_wal_and_foreign_keys_enabled(app):
    with app.app_context():
        mode = db.session.execute(text("PRAGMA journal_mode")).scalar()
        fk = db.session.execute(text("PRAGMA foreign_keys")).scalar()
        assert str(mode).lower() == "wal"
        assert int(fk) == 1


def test_delete_user_with_owned_rows_succeeds_under_fk_enforcement(auth_client, app):
    # Regression: foreign_keys=ON must not RESTRICT account deletion when the
    # user owns cascade-able rows (API tokens, notifiers). Would 500 without the
    # ORM cascades on User.api_tokens / User.notifiers.
    assert auth_client.post("/api/v1/tokens", json={"name": "k"}).status_code == 201
    assert auth_client.post(
        "/api/v1/notifiers", json={"name": "n", "url": "tgram://a/b"}
    ).status_code == 201
    # Seed a SECOND owner so the deleting user isn't the last one — the
    # last-owner self-delete guard would otherwise (correctly) 409 here, which
    # is a different invariant tested in test_self_delete_owner_guard. This test
    # is about the FK cascade, so keep a co-owner present.
    from app.models import Group, User
    from app.auth import hash_password
    with app.app_context():
        gid = db.session.query(Group).first().id
        db.session.add(User(name="Co", email="co@t.com",
                            password_hash=hash_password("x"),
                            is_owner=True, group_id=gid))
        db.session.commit()
    assert auth_client.delete("/api/v1/users/self").status_code == 204


def test_backup_and_restore_verification_roundtrip(tmp_path):
    """DR gate: seed a data dir, back it up, then run the restore-verifier and
    require it to PASS (checksums, integrity, app boot, count match)."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    class SeedConfig(Config):
        DATA_DIR = str(data_dir)
        DATABASE_URL = None
        DISABLE_AUTH = True
        RATELIMIT_ENABLED = False

    seed_app = create_app(SeedConfig)
    c = seed_app.test_client()
    for name in ("Drill", "Hammer", "Wrench"):
        assert c.post("/api/v1/items", json={"name": name}).status_code == 201
    # Fold the WAL into the main DB file so the online backup captures everything.
    with seed_app.app_context():
        db.session.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
        db.session.commit()

    backup_dir = tmp_path / "backup"
    report = tmp_path / "report.json"
    env = {**os.environ, "PYTHONPATH": os.path.join(_REPO, "backend")}

    b = subprocess.run(
        [sys.executable, os.path.join(_REPO, "scripts", "backup.py"),
         "--data-dir", str(data_dir), "--out", str(backup_dir)],
        capture_output=True, text=True, env=env,
    )
    assert b.returncode == 0, b.stderr

    r = subprocess.run(
        [sys.executable, os.path.join(_REPO, "scripts", "restore_verify.py"),
         "--backup", str(backup_dir), "--report", str(report)],
        capture_output=True, text=True, env=env,
    )
    assert r.returncode == 0, r.stdout + r.stderr

    result = json.loads(report.read_text())
    assert result["passed"] is True
    names = {ch["name"]: ch["ok"] for ch in result["checks"]}
    assert names["integrity_check"] and names["item_count_matches_backup"]
    # 3 items seeded → 3 restored.
    detail = next(ch["detail"] for ch in result["checks"]
                  if ch["name"] == "item_count_matches_backup")
    assert "restored=3" in detail


def test_restore_verification_counts_every_household(tmp_path):
    """The verifier reads as the local user. On an install with sign-in, the items are
    in another household (and can be hidden), and a good backup was reported as FAIL."""
    from app.models import Group, Item

    data_dir = tmp_path / "data"
    data_dir.mkdir()

    class SeedConfig(Config):
        DATA_DIR = str(data_dir)
        DATABASE_URL = None
        DISABLE_AUTH = True
        RATELIMIT_ENABLED = False

    seed_app = create_app(SeedConfig)
    assert seed_app.test_client().get("/api/v1/items").status_code == 200  # makes the local user
    with seed_app.app_context():
        other = Group(name="Registered household")
        db.session.add(other)
        db.session.flush()
        db.session.add_all([Item(name="Drill", group_id=other.id),
                            Item(name="Present", group_id=other.id, hidden=True)])
        db.session.commit()

    backup_dir, report = tmp_path / "backup", tmp_path / "report.json"
    env = {**os.environ, "PYTHONPATH": os.path.join(_REPO, "backend")}
    for script, *args in (
            ["backup.py", "--data-dir", str(data_dir), "--out", str(backup_dir)],
            ["restore_verify.py", "--backup", str(backup_dir), "--report", str(report)]):
        r = subprocess.run([sys.executable, os.path.join(_REPO, "scripts", script), *args],
                           capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
    detail = {c["name"]: c["detail"] for c in json.loads(report.read_text())["checks"]}
    assert detail["item_count_matches_backup"] == "restored=2 manifest=2"


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_ready_reports_mcp_disabled(app, client, monkeypatch):
    monkeypatch.setitem(app.config["SETTINGS"].values, "MCP_ENABLED", False)
    assert client.get("/api/v1/ready").get_json()["checks"]["mcp"] == "disabled"


def test_ready_reports_mcp_down_but_stays_ready(app, client, monkeypatch):
    # A dead sidecar must not fail readiness: the healthcheck would otherwise
    # restart the whole container while the REST API is serving fine.
    monkeypatch.setitem(app.config["SETTINGS"].values, "MCP_ENABLED", True)
    monkeypatch.setitem(app.config["SETTINGS"].values, "MCP_PORT", _free_port())
    r = client.get("/api/v1/ready")
    assert r.status_code == 200
    assert r.get_json()["ready"] is True
    assert r.get_json()["checks"]["mcp"] == "down"


def test_ready_reports_mcp_ok_when_listening(app, client, monkeypatch):
    import socket
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        monkeypatch.setitem(app.config["SETTINGS"].values, "MCP_ENABLED", True)
        monkeypatch.setitem(app.config["SETTINGS"].values, "MCP_PORT",
                            srv.getsockname()[1])
        assert client.get("/api/v1/ready").get_json()["checks"]["mcp"] == "ok"


# ---- digest dead-man's-switch: the heartbeat ping on dispatch_alerts --------
#
# The monitor's contract: every /notifiers/dispatch call fires the group's
# heartbeat_url exactly once (the three exits are mutually exclusive), the
# dispatch response is unchanged on every path, a failing ping can never fail
# the request, and with no URL stored dispatch is fully inert (no network).

# A public IP literal: url_is_safe needs no DNS for it, so the tests are
# deterministic in any sandbox (httpx.get itself is monkeypatched below).
_HB_URL = "https://93.184.216.34/hb?t=***"


def _set_heartbeat_url(app, gid, url):
    with app.app_context():
        db.session.query(Group).filter_by(id=gid).first().heartbeat_url = url
        db.session.commit()


def _seed_overdue_checkout(app, gid):
    """One overdue lend → non-empty digest → dispatch takes the send path."""
    with app.app_context():
        db.session.add(Item(name="Ladder", group_id=gid, checked_out=True,
                            checked_out_to="Bob",
                            checkout_due=datetime.now() - timedelta(days=2)))
        db.session.commit()


def _spy_httpx_get(monkeypatch):
    """Replace httpx.get with a call recorder; returns the calls list."""
    import httpx
    calls = []
    monkeypatch.setattr(httpx, "get", lambda url, **kw: calls.append((url, kw)))
    return calls


def test_dispatch_pings_heartbeat_once_on_the_send_path(auth_client, app, gid,
                                                        monkeypatch, caplog):
    _seed_overdue_checkout(app, gid)
    _set_heartbeat_url(app, gid, _HB_URL)
    calls = _spy_httpx_get(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="homehoard.notify"):
        r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200
    body = r.get_json()
    # Response unchanged: the normal send-path shape (no notifiers in the group).
    assert body["digest"]["isEmpty"] is False
    assert body["sent"] == 0 and body["attempted"] == 0
    assert len(calls) == 1  # exactly once — not per notifier, not per section
    url, kwargs = calls[0]
    assert url == _HB_URL
    assert kwargs.get("timeout") == 3.0  # bounded
    # No follow_redirects kwarg: httpx's default of NOT following keeps the
    # 302-to-internal residual (documented in url_is_safe) closed.
    assert "follow_redirects" not in kwargs
    # No success log: the external monitor is the observability, not the logs.
    assert [rec for rec in caplog.records
            if rec.name == "homehoard.notify"] == []


def test_dispatch_pings_heartbeat_once_when_the_digest_is_empty(auth_client,
                                                                app, gid,
                                                                monkeypatch):
    # A quiet day is still a live dispatcher: the skip exit pings too.
    _set_heartbeat_url(app, gid, _HB_URL)
    calls = _spy_httpx_get(monkeypatch)
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200
    assert r.get_json()["skipped"] == "no alerts"
    assert len(calls) == 1


def test_dispatch_pings_heartbeat_once_on_the_force_403(auth_client, app, gid,
                                                        monkeypatch):
    # The refused-force exit pings too: a 403 is still a live dispatcher.
    with app.app_context():
        db.session.query(User).filter_by(email="t@t.com").first().is_owner = False
        db.session.commit()
    _set_heartbeat_url(app, gid, _HB_URL)
    calls = _spy_httpx_get(monkeypatch)
    r = auth_client.post("/api/v1/notifiers/dispatch?force=1")
    assert r.status_code == 403
    assert r.get_json()["error"] == "Only an owner can use force."
    assert len(calls) == 1


def test_dispatch_is_fully_inert_when_no_heartbeat_url_is_set(auth_client, app,
                                                              gid, monkeypatch):
    import httpx
    calls = []
    monkeypatch.setattr(httpx, "get", lambda url, **kw: calls.append(url))
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200
    assert r.get_json()["skipped"] == "no alerts"  # response unchanged
    assert calls == []  # feature off → no network at all


def test_a_failing_heartbeat_ping_cannot_fail_the_dispatch(auth_client, app,
                                                           gid, monkeypatch,
                                                           caplog):
    import httpx
    _seed_overdue_checkout(app, gid)
    _set_heartbeat_url(app, gid, _HB_URL)

    def _timed_out(url, **kw):
        raise httpx.TimeoutException("read timed out after 3s")

    monkeypatch.setattr(httpx, "get", _timed_out)
    with caplog.at_level(logging.WARNING, logger="homehoard.notify"):
        r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200
    body = r.get_json()
    # The normal send-path response, exactly as if the ping had succeeded.
    assert body["digest"]["isEmpty"] is False
    assert body["sent"] == 0 and body["attempted"] == 0
    # ONE warning, type + scheme only — never the URL, whose query is the token.
    records = [rec for rec in caplog.records if rec.name == "homehoard.notify"]
    assert len(records) == 1
    msg = records[0].getMessage()
    assert "TimeoutException" in msg and "https" in msg
    assert "SECRET-TOKEN" not in msg and "93.184.216.34" not in msg


def test_ping_heartbeat_is_inert_for_missing_and_blank_urls(monkeypatch):
    from types import SimpleNamespace

    from app.services.notify import ping_heartbeat
    calls = _spy_httpx_get(monkeypatch)
    for blank in (None, "", "   "):
        ping_heartbeat(SimpleNamespace(heartbeat_url=blank))
    ping_heartbeat(SimpleNamespace())  # group-like object without the attribute
    assert calls == []


def test_ping_heartbeat_refuses_an_internal_url_without_requesting(caplog,
                                                                   monkeypatch):
    # The SSRF gate covers the ping path too: metadata IP → one scheme-only
    # warning, no request, and the token in the query never reaches the log.
    from types import SimpleNamespace

    from app.services.notify import ping_heartbeat
    calls = _spy_httpx_get(monkeypatch)
    secret = "http://169.254.169.254/latest/meta-data?t=***"
    with caplog.at_level(logging.WARNING, logger="homehoard.notify"):
        ping_heartbeat(SimpleNamespace(heartbeat_url=secret))
    assert calls == []  # blocked before any request
    records = [rec for rec in caplog.records if rec.name == "homehoard.notify"]
    assert len(records) == 1
    msg = records[0].getMessage()
    assert "http" in msg  # names the scheme only
    assert "169.254.169.254" not in msg and "SECRET-TOKEN" not in msg


# ---- digest dead-man's-switch: the heartbeat config + report endpoints -------
#
# The config pair is owner-only and redacted: the full URL (query = the
# monitor's token) never leaves the backend — GET answers {'url': None} unset
# or {'url': '<scheme>://'} set. The report POST is the HA component's
# digest-sent ping: standard route auth, one ping per call, 200 even when the
# ping raises.

def _stored_heartbeat_url(app, gid):
    with app.app_context():
        return db.session.query(Group).filter_by(id=gid).first().heartbeat_url


def test_heartbeat_report_pings_once_and_returns_the_view(auth_client, app, gid,
                                                          monkeypatch):
    _set_heartbeat_url(app, gid, _HB_URL)
    calls = _spy_httpx_get(monkeypatch)
    r = auth_client.post("/api/v1/notifiers/heartbeat")
    assert r.status_code == 200
    assert len(calls) == 1  # exactly one ping per report
    url, kwargs = calls[0]
    assert url == _HB_URL
    assert kwargs.get("timeout") == 3.0
    # The report answers with the redacted view, like GET/PUT.
    assert r.get_json() == {"url": "https://"}


def test_heartbeat_report_requires_auth_and_does_not_ping(client, monkeypatch):
    # Mirrors test_diagnostics_requires_auth: anonymous → 401, no ping.
    calls = _spy_httpx_get(monkeypatch)
    r = client.post("/api/v1/notifiers/heartbeat")
    assert r.status_code == 401
    assert calls == []


def test_heartbeat_config_never_echoes_the_url(auth_client, app, gid):
    # PUT a full URL: the response (and every later GET) carries the scheme
    # only — the host and the token-bearing query must be absent everywhere.
    r = auth_client.put("/api/v1/notifiers/heartbeat", json={"url": _HB_URL})
    assert r.status_code == 200
    assert r.get_json() == {"url": "https://"}
    for raw in (r.get_data(as_text=True),
                auth_client.get("/api/v1/notifiers/heartbeat").get_data(as_text=True)):
        assert "SECRET-TOKEN" not in raw
        assert "93.184.216.34" not in raw
    assert _stored_heartbeat_url(app, gid) == _HB_URL  # full URL stored server-side
    # Complete rollback: {'url': ''} clears to NULL, the feature goes inert.
    c = auth_client.put("/api/v1/notifiers/heartbeat", json={"url": ""})
    assert c.status_code == 200
    assert c.get_json() == {"url": None}
    assert _stored_heartbeat_url(app, gid) is None
    assert auth_client.get("/api/v1/notifiers/heartbeat").get_json() == {"url": None}
    # A missing url (or null) clears too.
    auth_client.put("/api/v1/notifiers/heartbeat", json={"url": _HB_URL})
    assert auth_client.put("/api/v1/notifiers/heartbeat",
                           json={}).get_json() == {"url": None}
    assert _stored_heartbeat_url(app, gid) is None


def test_heartbeat_config_is_owner_only(auth_client, app, gid, monkeypatch):
    # GET/PUT mirror dispatch's force lever: non-owner → 403, nothing changes.
    with app.app_context():
        db.session.query(User).filter_by(email="t@t.com").first().is_owner = False
        db.session.commit()
    assert auth_client.get("/api/v1/notifiers/heartbeat").status_code == 403
    assert auth_client.put("/api/v1/notifiers/heartbeat",
                           json={"url": _HB_URL}).status_code == 403
    assert _stored_heartbeat_url(app, gid) is None
    # The report stays open to any authenticated member, exactly like
    # dispatch's normal send.
    calls = _spy_httpx_get(monkeypatch)
    assert auth_client.post("/api/v1/notifiers/heartbeat").status_code == 200
    assert calls == []  # no URL stored → inert, but the report is not refused


def test_heartbeat_put_rejects_bad_urls_leaving_the_stored_value(auth_client,
                                                                 app, gid):
    _set_heartbeat_url(app, gid, _HB_URL)
    bad_urls = [
        "http://169.254.169.254/latest/meta-data",  # SSRF: internal metadata IP
        "ftp://93.184.216.34/f",                    # not http/https
        "93.184.216.34/hb",                         # no scheme
        "https://" + "a" * 2046,                    # over the 2048-char cap
        123,                                        # not a string
    ]
    for bad in bad_urls:
        r = auth_client.put("/api/v1/notifiers/heartbeat", json={"url": bad})
        assert r.status_code == 422, bad
        assert r.get_json()["error"]  # create_notifier-style error message
        # Refused: the stored URL is untouched.
        assert _stored_heartbeat_url(app, gid) == _HB_URL


def test_heartbeat_report_with_raising_ping_still_returns_200(auth_client, app,
                                                              gid, monkeypatch):
    # A dead monitor endpoint must never fail the report: ping_heartbeat
    # swallows it, the route still answers 200 + the view.
    import httpx

    def _timed_out(url, **kw):
        raise httpx.TimeoutException("read timed out after 3s")

    _set_heartbeat_url(app, gid, _HB_URL)
    monkeypatch.setattr(httpx, "get", _timed_out)
    r = auth_client.post("/api/v1/notifiers/heartbeat")
    assert r.status_code == 200
    assert r.get_json() == {"url": "https://"}
