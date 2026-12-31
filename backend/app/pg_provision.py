"""Find + provision HomeHoard's database on the Shared PostgreSQL add-on.

When ``use_shared_postgres`` is enabled and we're running under Home Assistant,
discover the ``shared_postgres`` add-on, provision HomeHoard's OWN database, and
persist the resulting DSN to ``<data_dir>/.database_url``. ``Config.sqlalchemy_uri``
reads that file (gated on the same flag), so the app comes up on Postgres.

Best-effort: any failure logs to stderr and leaves HomeHoard on SQLite — this
must never block startup. Run once from the entrypoint, before the server:
``python3 -m app.pg_provision``.

Token bootstrap: prefer the operator-set ``postgres_provision_token``; otherwise
read it from the Supervisor discovery message the add-on publishes (works only if
the platform exposes it to sibling add-ons). If neither yields a token, we log a
clear instruction and stay on SQLite.

Mirrors myMeal's ``app.pg_provision`` so all three add-ons provision the same way;
the Shared PostgreSQL add-on is app-neutral and creates one database + role per app.
"""
import json
import os
import re
import sys
import urllib.request
from urllib.parse import urlsplit

DSN_FILENAME = ".database_url"
API_PORT = 8087
APP_NAME = "homehoard"
# Only accept the driver HomeHoard ships. A malformed/foreign DSN written here
# would brick every subsequent boot at create_app, so reject it and stay on
# SQLite rather than persist something we can't load.
DSN_PREFIX = "postgresql+psycopg://"
_SUPERVISOR_TIMEOUT = 5
# The Shared PostgreSQL add-on, by EXACT slug: installed from its repository the
# Supervisor prefixes an 8-hex repository hash; installed locally it is
# `local_`-prefixed. A substring match on "postgres" would hand the provisioning
# bearer token to any add-on a user installs with that word in its name.
_SHARED_POSTGRES_SLUG_RE = re.compile(r"^(?:[0-9a-f]{8}|local)_shared_postgres$|^shared_postgres$")
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,251}[A-Za-z0-9])?$")


def _log(message: str) -> None:
    # Never log the token or the full DSN (it carries a password) — only status.
    print(f"HomeHoard: pg_provision: {message}", file=sys.stderr)


def _supervisor_get(path: str):
    """GET a Supervisor endpoint with the add-on token; return parsed ``data`` or
    None. Requires ``hassio_api: true`` in the add-on config. Never raises."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return None
    req = urllib.request.Request(
        f"http://supervisor{path}", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=_SUPERVISOR_TIMEOUT) as resp:
            body = json.loads(resp.read() or b"{}")
    except Exception as exc:  # noqa: BLE001 - discovery is optional, never fatal
        _log(f"supervisor GET {path} failed: {exc}")
        return None
    return body.get("data") if isinstance(body, dict) else None


def _supervisor_addons() -> list:
    data = _supervisor_get("/addons")
    return (data or {}).get("addons") or []


def _discovery_config():
    """The shared_postgres discovery message config ({host, port, provision_url,
    token}), if the Supervisor exposes the discovery list to us. Best-effort.

    Only a message whose sender (the Supervisor-attested ``addon`` slug) is the
    exact Shared PostgreSQL slug is accepted: any add-on may post a
    ``shared_postgres`` discovery, and its token/provision_url would otherwise be
    used as the provisioning bearer token."""
    data = _supervisor_get("/discovery")
    messages = data.get("discovery", []) if isinstance(data, dict) else (data or [])
    for msg in messages:
        if (
            isinstance(msg, dict)
            and msg.get("service") == "shared_postgres"
            and _is_shared_postgres_slug(msg.get("addon"))
        ):
            return msg.get("config") or {}
    return None


def _is_shared_postgres_slug(slug) -> bool:
    return isinstance(slug, str) and bool(_SHARED_POSTGRES_SLUG_RE.match(slug))


def _shared_postgres_hosts() -> list:
    """Hostnames of the Shared PostgreSQL add-on(s), taken from the Supervisor's
    own add-on info (never from a discovery message)."""
    hosts = []
    for addon in _supervisor_addons():
        slug = addon.get("slug", "") if isinstance(addon, dict) else ""
        if not _is_shared_postgres_slug(slug):
            continue
        info = _supervisor_get(f"/addons/{slug}/info") or {}
        host = str(info.get("hostname") or addon.get("hostname") or slug.replace("_", "-"))
        if _HOSTNAME_RE.match(host) and host not in hosts:
            hosts.append(host)
    return hosts


def _discovered_url_is_trusted(url, hosts) -> bool:
    """A discovery-supplied provision URL is only usable if it is plain http, has
    no credentials, and points at a host the Supervisor itself reports for the
    Shared PostgreSQL add-on. Anything else would receive our bearer token."""
    try:
        parts = urlsplit(str(url))
        _ = parts.port  # raises ValueError on a malformed port
    except ValueError:
        return False
    return (
        parts.scheme == "http"
        and parts.username is None
        and parts.password is None
        and (parts.hostname or "").lower() in {h.lower() for h in hosts}
    )


def _candidate_provision_urls(cfg):
    """Provisioning-API URLs to try, most-specific first: the discovered
    provision_url (only if it passes ``_discovered_url_is_trusted``), then one
    per Shared PostgreSQL add-on host reported by the Supervisor. Every URL is
    ``http://`` with a Supervisor-reported host."""
    hosts = _shared_postgres_hosts()
    urls, seen = [], set()

    def add(url):
        if url and url not in seen:
            seen.add(url)
            urls.append(url)

    if cfg and cfg.get("provision_url"):
        if _discovered_url_is_trusted(cfg["provision_url"], hosts):
            add(cfg["provision_url"])
        else:
            _log("ignoring discovered provision_url: not http:// to a Supervisor-reported "
                 "Shared PostgreSQL host")
    for host in hosts:
        add(f"http://{host}:{API_PORT}/provision")
    return urls


def _existing_sqlite_has_data() -> bool:
    """True if the built-in SQLite DB exists and is non-empty — provisioning a fresh
    (empty) Postgres now would strand it. On a first-ever boot the file does not
    exist yet, so a clean install still provisions normally."""
    from app.settings import load_settings

    path = os.path.join(load_settings().data_dir, f"{APP_NAME}.db")
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False


def _provision(url: str, token: str):
    # Defence in depth at the point of use: the bearer token only ever goes out
    # over plain http:// to the add-on network; any other scheme is rejected.
    if urlsplit(url).scheme != "http":
        raise ValueError("provision URL must use http://")
    payload = json.dumps({"app": APP_NAME}).encode()
    req = urllib.request.Request(
        url, data=payload, method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read() or b"{}").get("dsn")


def main() -> int:
    # Resolve through the registry, not Config: this runs as its own
    # process BEFORE the app, and the entrypoint no longer exports
    # options.json into the environment. Reading env alone would silently
    # disable shared PostgreSQL for every add-on user.
    from app.settings import load_settings

    settings = load_settings()
    data_dir = settings.data_dir

    if (settings.DATABASE_URL or "").strip():
        return 0  # explicit URL wins; nothing to provision
    if not settings.USE_SHARED_POSTGRES:
        return 0

    dsn_path = os.path.join(data_dir, DSN_FILENAME)
    if os.path.isfile(dsn_path):
        with open(dsn_path) as fh:
            if fh.read().strip():
                # Steady state on shared PostgreSQL. Logged because this was the
                # one path that returned silently: an operator reading the log
                # could not tell "using the provisioned database" apart from
                # "provisioning never ran".
                _log("using the shared PostgreSQL database from an earlier start")
                return 0

    # Don't strand existing data: if a populated SQLite DB is present and the
    # operator hasn't also asked to migrate it, provisioning a fresh empty
    # Postgres would silently serve a blank app. Stay on SQLite and tell them how
    # to move the data over. (With migrate_from_sqlite on we DO provision, and
    # _maybe_boot_migrate copies SQLite into the new database before serving.)
    if _existing_sqlite_has_data() and not settings.MIGRATE_FROM_SQLITE:
        _log("use_shared_postgres is on, but the local SQLite database has data, so HomeHoard "
             "stays on SQLite. To copy the data to the shared PostgreSQL, turn on "
             "migrate_from_sqlite and restart")
        return 0

    if not os.environ.get("SUPERVISOR_TOKEN"):
        _log("use_shared_postgres works only in Home Assistant. "
             "HomeHoard stays on SQLite")
        return 0

    cfg = _discovery_config()
    token = (settings.POSTGRES_PROVISION_TOKEN or (cfg or {}).get("token") or "").strip()
    if not token:
        _log("there is no provisioning token, so HomeHoard stays on SQLite. Set "
             "'postgres_provision_token' to the token of the Shared PostgreSQL "
             "add-on (its Log or Settings shows it)")
        return 0

    # Candidates are http:// URLs on hosts the Supervisor reported for the exact
    # Shared PostgreSQL slug. HA add-ons share a semi-trusted internal network;
    # the DSN-scheme check below is the backstop against a bad/foreign response
    # being persisted.
    for url in _candidate_provision_urls(cfg):
        try:
            dsn = _provision(url, token)
        except Exception as exc:  # noqa: BLE001 - try the next candidate
            _log(f"provision via {url} failed: {exc}")
            continue
        if not dsn:
            continue
        if not dsn.startswith(DSN_PREFIX):
            _log(f"ignoring provision response with unsupported DSN scheme from {url}")
            continue
        os.makedirs(data_dir, exist_ok=True)
        fd = os.open(dsn_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(dsn)
        _log("created a shared PostgreSQL database and now uses it")
        return 0

    _log("cannot reach the Shared PostgreSQL add-on, so HomeHoard stays on SQLite. "
         "It tries again at the next start")
    return 0


if __name__ == "__main__":
    sys.exit(main())
