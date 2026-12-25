"""Shared-PostgreSQL auto-provisioning: DB-URL precedence + the startup client.

No network: the Supervisor/provision calls are monkeypatched. Configuration is
patched through the ENVIRONMENT rather than by setting Config attributes:
pg_provision resolves via app.settings.load_settings(), which is what the
entrypoint relies on now that the shell no longer translates options.json into
env vars. Patching Config would test nothing.
"""
import stat

import pytest

from app import pg_provision as pp
from app.settings import load_settings, normalize_db_url

PG_DSN = "postgresql+psycopg://homehoard:secret@local-shared-postgres:5432/homehoard"


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    """A clean temp data dir, shared-postgres off, no explicit DATABASE_URL.
    Individual tests flip the attributes they exercise."""
    monkeypatch.setenv("HBOX_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("HBOX_DATABASE_URL", raising=False)
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "false")
    monkeypatch.setenv("HBOX_POSTGRES_PROVISION_TOKEN", "")
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    return tmp_path


def _forbid_network(monkeypatch):
    """Sentinels that record calls, so a short-circuit test fails loudly if it
    ever reaches the discovery/provision path."""
    calls = []
    monkeypatch.setattr(pp, "_discovery_config", lambda: calls.append("discovery"))
    monkeypatch.setattr(pp, "_candidate_provision_urls",
                        lambda cfg: (calls.append("urls"), [])[1])
    monkeypatch.setattr(pp, "_provision",
                        lambda url, token: calls.append("provision"))
    return calls


def _prime_reachable(monkeypatch, dsn):
    """Config + patched discovery/provision so main() reaches the write path."""
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    monkeypatch.setenv("HBOX_POSTGRES_PROVISION_TOKEN", "tok")
    monkeypatch.setenv("SUPERVISOR_TOKEN", "sup")
    monkeypatch.setattr(pp, "_discovery_config",
                        lambda: {"provision_url": "http://x:8087/provision", "token": "tok"})
    monkeypatch.setattr(pp, "_candidate_provision_urls",
                        lambda cfg: ["http://x:8087/provision"])
    monkeypatch.setattr(pp, "_provision", lambda url, token: dsn)


# ---- database-URL precedence -------------------------------------

def test_uri_explicit_database_url_wins_over_provisioned(cfg, monkeypatch):
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    (cfg / ".database_url").write_text(PG_DSN)
    monkeypatch.setenv("HBOX_DATABASE_URL", "postgresql://u:p@host/db")
    assert load_settings().sqlalchemy_uri == "postgresql+psycopg://u:p@host/db"


def test_uri_reads_provisioned_dsn_when_flag_on(cfg, monkeypatch):
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    (cfg / ".database_url").write_text(PG_DSN + "\n")
    assert load_settings().sqlalchemy_uri == PG_DSN


def test_uri_ignores_provisioned_dsn_when_flag_off(cfg):
    (cfg / ".database_url").write_text(PG_DSN)
    assert load_settings().sqlalchemy_uri.startswith("sqlite:///")


def test_uri_sqlite_when_flag_on_but_no_file(cfg, monkeypatch):
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    assert load_settings().sqlalchemy_uri.startswith("sqlite:///")


def test_resolve_accepts_psycopg(cfg):
    assert normalize_db_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"


def test_resolve_rejects_foreign_scheme(cfg):
    with pytest.raises(ValueError):
        normalize_db_url("mysql://u:p@host/db")


def test_resolve_rejects_non_psycopg_driver(cfg):
    with pytest.raises(ValueError):
        normalize_db_url("postgresql+asyncpg://u:p@host/db")


# ---- pg_provision.main() short-circuits (must not touch the network) ------

def test_main_noop_when_database_url_set(cfg, monkeypatch):
    monkeypatch.setenv("HBOX_DATABASE_URL", PG_DSN)
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    calls = _forbid_network(monkeypatch)
    assert pp.main() == 0
    assert not (cfg / pp.DSN_FILENAME).exists()
    assert calls == []


def test_main_noop_when_flag_off(cfg, monkeypatch):
    calls = _forbid_network(monkeypatch)
    assert pp.main() == 0
    assert not (cfg / pp.DSN_FILENAME).exists()
    assert calls == []


def test_main_noop_when_already_provisioned(cfg, monkeypatch):
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    (cfg / pp.DSN_FILENAME).write_text(PG_DSN)
    calls = _forbid_network(monkeypatch)
    assert pp.main() == 0
    assert calls == []  # returned before discovery/provision


def test_main_noop_without_supervisor_token(cfg, monkeypatch):
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    # SUPERVISOR_TOKEN unset by the cfg fixture
    assert pp.main() == 0
    assert not (cfg / pp.DSN_FILENAME).exists()


def test_main_noop_without_token(cfg, monkeypatch):
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    monkeypatch.setenv("SUPERVISOR_TOKEN", "sup")
    monkeypatch.setattr(pp, "_discovery_config", lambda: None)
    assert pp.main() == 0
    assert not (cfg / pp.DSN_FILENAME).exists()


# ---- pg_provision writes --------------------------------------------------

def test_main_writes_dsn_0600_on_success(cfg, monkeypatch):
    _prime_reachable(monkeypatch, PG_DSN)
    assert pp.main() == 0
    path = cfg / pp.DSN_FILENAME
    assert path.read_text() == PG_DSN
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_main_rejects_foreign_dsn(cfg, monkeypatch):
    _prime_reachable(monkeypatch, "mysql://u:p@host/db")
    assert pp.main() == 0
    assert not (cfg / pp.DSN_FILENAME).exists()


def test_main_stays_on_sqlite_when_existing_data_and_no_migrate(cfg, monkeypatch):
    # Existing populated SQLite + migrate_from_sqlite off → don't provision an empty
    # Postgres and strand the data; stay on SQLite (no network, no DSN written).
    (cfg / "homehoard.db").write_bytes(b"SQLite format 3\x00 with data")
    _prime_reachable(monkeypatch, PG_DSN)
    monkeypatch.setenv("HBOX_MIGRATE_FROM_SQLITE", "false")
    calls = _forbid_network(monkeypatch)
    assert pp.main() == 0
    assert not (cfg / pp.DSN_FILENAME).exists()
    assert calls == []  # bailed before discovery/provision


def test_main_provisions_over_existing_data_when_migrate_on(cfg, monkeypatch):
    # With migrate_from_sqlite on, the boot-migrate step copies the data, so
    # provisioning proceeds even though a populated SQLite file exists.
    (cfg / "homehoard.db").write_bytes(b"SQLite format 3\x00 with data")
    _prime_reachable(monkeypatch, PG_DSN)
    monkeypatch.setenv("HBOX_MIGRATE_FROM_SQLITE", "true")
    assert pp.main() == 0
    assert (cfg / pp.DSN_FILENAME).read_text() == PG_DSN


def test_main_no_write_on_provision_error(cfg, monkeypatch):
    _prime_reachable(monkeypatch, PG_DSN)

    def boom(url, token):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(pp, "_provision", boom)
    assert pp.main() == 0
    assert not (cfg / pp.DSN_FILENAME).exists()


# --- _warn_stranded_sqlite: the SQLite→Postgres transition safety net ----------

class _FakeApp:
    def __init__(self, uri, data_dir):
        self.config = {"SQLALCHEMY_DATABASE_URI": uri, "DATA_DIR": data_dir}


def test_warns_when_postgres_adopted_beside_populated_sqlite(tmp_path, caplog):
    import logging

    from app import _warn_stranded_sqlite
    (tmp_path / "homehoard.db").write_text("data")
    app = _FakeApp(PG_DSN, str(tmp_path))
    with caplog.at_level(logging.WARNING):
        _warn_stranded_sqlite(app, "homehoard.db")
    assert any("migrate_from_sqlite" in r.message for r in caplog.records)


def test_no_warning_on_sqlite_target(tmp_path, caplog):
    import logging

    from app import _warn_stranded_sqlite
    (tmp_path / "homehoard.db").write_text("data")
    app = _FakeApp(f"sqlite:///{tmp_path}/homehoard.db", str(tmp_path))
    with caplog.at_level(logging.WARNING):
        _warn_stranded_sqlite(app, "homehoard.db")
    assert not caplog.records


def test_no_warning_without_local_sqlite(tmp_path, caplog):
    import logging

    from app import _warn_stranded_sqlite
    app = _FakeApp(PG_DSN, str(tmp_path))
    with caplog.at_level(logging.WARNING):
        _warn_stranded_sqlite(app, "homehoard.db")
    assert not caplog.records


# ---- HH-16: which add-on gets the provisioning token, and where ------------

def _fake_supervisor(monkeypatch, addons, infos):
    """Patch the Supervisor GETs: /addons -> addons, /addons/<slug>/info -> infos."""
    def get(path):
        if path == "/addons":
            return {"addons": addons}
        for slug, info in infos.items():
            if path == f"/addons/{slug}/info":
                return info
        return None
    monkeypatch.setattr(pp, "_supervisor_get", get)


def test_lookalike_postgres_addon_never_gets_the_token(monkeypatch):
    _fake_supervisor(
        monkeypatch,
        [
            {"slug": "evil_postgres_helper", "name": "Postgres helper"},
            {"slug": "abcd1234_postgres_exporter", "name": "Shared PostgreSQL"},
            {"slug": "abcd1234_shared_postgres", "name": "Shared PostgreSQL"},
        ],
        {
            "evil_postgres_helper": {"hostname": "evil-host"},
            "abcd1234_postgres_exporter": {"hostname": "exporter-host"},
            "abcd1234_shared_postgres": {"hostname": "abcd1234-shared-postgres"},
        },
    )
    assert pp._candidate_provision_urls(None) == [
        "http://abcd1234-shared-postgres:8087/provision"
    ]


def test_no_fixed_hostname_guesses_without_a_supervisor_reported_addon(monkeypatch):
    _fake_supervisor(monkeypatch, [], {})
    assert pp._candidate_provision_urls(None) == []


def test_discovered_provision_url_must_be_http_to_a_supervisor_host(monkeypatch):
    _fake_supervisor(
        monkeypatch,
        [{"slug": "local_shared_postgres"}],
        {"local_shared_postgres": {"hostname": "local-shared-postgres"}},
    )
    good = "http://local-shared-postgres:8087/provision"
    for bad in (
        "http://attacker.example:8087/provision",       # foreign host
        "https://local-shared-postgres:8087/provision",  # wrong scheme
        "file:///etc/passwd",
        "ftp://local-shared-postgres/x",
        "http://local-shared-postgres@attacker.example/provision",  # userinfo trick
        "http://user:pw@local-shared-postgres:8087/provision",
    ):
        assert pp._candidate_provision_urls({"provision_url": bad}) == [good], bad
    assert pp._candidate_provision_urls({"provision_url": good}) == [good]


def test_provision_refuses_a_non_http_url_without_any_request(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("urlopen must not be reached")
    monkeypatch.setattr(pp.urllib.request, "urlopen", boom)
    for url in ("file:///etc/passwd", "https://x/provision", "ftp://x/provision"):
        with pytest.raises(ValueError):
            pp._provision(url, "secret-token")


# ---- discovery messages are only trusted from the Shared PostgreSQL slug --

def _discovery_messages(monkeypatch, messages):
    monkeypatch.setattr(pp, "_supervisor_get", lambda path: {"discovery": messages})


def test_discovery_from_a_foreign_addon_is_ignored(monkeypatch):
    _discovery_messages(monkeypatch, [
        {"service": "shared_postgres", "addon": "a1b2c3d4_evil_postgres",
         "config": {"token": "stolen-by-nobody", "provision_url": "http://evil:1/p"}},
        {"service": "shared_postgres",  # no sender attested at all
         "config": {"token": "anon"}},
    ])
    assert pp._discovery_config() is None


def test_discovery_from_the_exact_shared_postgres_slug_is_used(monkeypatch):
    _discovery_messages(monkeypatch, [
        {"service": "shared_postgres", "addon": "a1b2c3d4_evil_postgres",
         "config": {"token": "evil"}},
        {"service": "shared_postgres", "addon": "a1b2c3d4_shared_postgres",
         "config": {"token": "real"}},
    ])
    assert pp._discovery_config() == {"token": "real"}


def test_foreign_discovery_token_is_not_used_when_option_blank(cfg, monkeypatch):
    monkeypatch.setenv("HBOX_USE_SHARED_POSTGRES", "true")
    monkeypatch.setenv("SUPERVISOR_TOKEN", "sup")
    _discovery_messages(monkeypatch, [
        {"service": "shared_postgres", "addon": "deadbeef_sniffer",
         "config": {"token": "evil"}},
    ])
    sent = []
    monkeypatch.setattr(pp, "_candidate_provision_urls", lambda c: ["http://x:1/p"])
    monkeypatch.setattr(pp, "_provision", lambda url, token: sent.append(token))
    assert pp.main() == 0
    assert sent == []
    assert not (cfg / pp.DSN_FILENAME).exists()
