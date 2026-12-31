"""Logging, request correlation ids, and log redaction.

The motivating defect: HomeHoard configured logging nowhere, so the effective
level for the app logger was WARNING and every ``_LOGGER.info(...)`` — most of
the startup and diagnostic logging — was silently discarded. The first test here
fails against that code.
"""
import logging
import os

import pytest

from app.logging_setup import (
    BACKUPS,
    MAX_BYTES,
    RedactingFilter,
    _prune_dead_process_logs,
    configure,
)
from app.logsafe import mask_email, redact, scrub

GOOD_SECRET = "u7Qf2xR9mKpL3vNwZaB5cDeF8gHjT1sYoP4iU6rE0nX"

# Resolved from this file, not a cwd-relative string: pointing at a path that
# does not exist made fileConfig a no-op and the regression test below passed
# for the wrong reason.
ALEMBIC_INI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "alembic.ini")


class _Settings:
    """Minimal stand-in for a resolved Settings object."""

    def __init__(self, data_dir, level="INFO", secrets=None):
        self.LOG_LEVEL = level
        self.data_dir = str(data_dir)
        self.values = secrets or {}


@pytest.fixture()
def restore_logging():
    """Snapshot and restore root logging, so configure() can't leak between tests."""
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    yield
    for h in list(root.handlers):
        root.removeHandler(h)
    for h in saved_handlers:
        root.addHandler(h)
    root.setLevel(saved_level)


# --------------------------------------------------------------------------
# The motivating bug
# --------------------------------------------------------------------------

def test_info_records_actually_reach_a_handler(tmp_path, restore_logging):
    """Before this release an INFO line went nowhere: no handler was configured
    and the effective level was WARNING."""
    configure(_Settings(tmp_path), process="test", force=True)

    log = logging.getLogger("homehoard.test")

    assert log.isEnabledFor(logging.INFO)
    assert logging.getLogger().handlers


def test_configure_writes_a_log_file_under_the_data_dir(tmp_path, restore_logging):
    path = configure(_Settings(tmp_path), process="test", force=True)

    logging.getLogger("homehoard.test").info("hello from the test")

    assert path is not None
    assert "hello from the test" in open(path).read()


def test_log_file_name_carries_the_pid(tmp_path, restore_logging):
    """One file per process: RotatingFileHandler rotation is not multi-process
    safe, and three processes write concurrently."""
    path = configure(_Settings(tmp_path), process="worker", force=True)

    assert os.path.basename(path) == f"worker-{os.getpid()}.log"


def test_timestamps_are_utc_with_an_explicit_z(tmp_path, restore_logging):
    """The container ships no tzdata, so local time is not available; saying so
    beats emitting an ambiguous naive timestamp."""
    path = configure(_Settings(tmp_path), process="test", force=True)

    logging.getLogger("homehoard.test").warning("stamped")

    first = open(path).read().split(" ")[0]
    assert first.endswith("Z")
    assert "T" in first


def test_configure_is_idempotent(tmp_path, restore_logging):
    """create_app runs per worker and in tests; handlers must not stack up."""
    configure(_Settings(tmp_path), process="test", force=True)
    before = len(logging.getLogger().handlers)

    configure(_Settings(tmp_path), process="test")  # force=False

    assert len(logging.getLogger().handlers) == before


def test_log_level_setting_is_respected(tmp_path, restore_logging):
    configure(_Settings(tmp_path, level="WARNING"), process="test", force=True)

    assert not logging.getLogger("homehoard.test").isEnabledFor(logging.INFO)


# --------------------------------------------------------------------------
# Redaction — the log file is what the debug tooling hands to a client
# --------------------------------------------------------------------------

def test_a_configured_secret_never_reaches_the_log_file(tmp_path, restore_logging):
    """The deployment's OWN secret, which matches no generic key pattern."""
    settings = _Settings(tmp_path, secrets={"SECRET_KEY": GOOD_SECRET})
    path = configure(settings, process="test", force=True)

    logging.getLogger("homehoard.test").warning("booting with %s", GOOD_SECRET)

    assert GOOD_SECRET not in open(path).read()


def test_a_database_password_in_a_traceback_is_redacted(tmp_path, restore_logging):
    """services/jobs.py and worker.py log bare tracebacks, and a driver error
    can carry the full DSN. This is the backstop for call sites that forget."""
    path = configure(_Settings(tmp_path), process="test", force=True)

    try:
        raise RuntimeError(
            "could not connect: postgresql+psycopg://homehoard:hunter2@db:5432/hh")
    except RuntimeError:
        logging.getLogger("homehoard.test").exception("job failed")

    assert "hunter2" not in open(path).read()


@pytest.mark.parametrize("secret,value", [
    ("sk-abcdefghijklmnop", "abcdefghijklmnop"),
    ("Bearer abcdefghijklmnop", "abcdefghijklmnop"),
    ("api_key=abcdefghijklmnop", "abcdefghijklmnop"),
    ("password=hunter2seekrit", "hunter2seekrit"),
    ("client_secret=abcdefghijklmnop", "abcdefghijklmnop"),
    ("postgresql://user:swordfish@host/db", "swordfish"),
])
def test_generic_credential_shapes_are_redacted(secret, value):
    """Asserts the SECRET IS GONE, not merely that "[redacted]" appears
    somewhere: a partial match (the pattern stopping at a space and leaving the
    token behind) would satisfy the weaker assertion."""
    out = redact(f"failure: {secret}")

    assert value not in out


def test_redact_removes_the_longest_match_first():
    """A short secret contained inside a longer one must not partially replace it."""
    out = redact("aaaa-bbbb-cccc and bbbb-cccc", ("bbbb-cccc", "aaaa-bbbb-cccc"))

    assert "aaaa-bbbb-cccc" not in out
    assert "bbbb-cccc" not in out


def test_redacting_filter_survives_a_broken_format_string(tmp_path, restore_logging):
    """A logging bug must never take the app down."""
    configure(_Settings(tmp_path), process="test", force=True)

    logging.getLogger("homehoard.test").info("%s %s", "only-one-arg")  # noqa: PLE1205

    assert RedactingFilter(()).filter(
        logging.LogRecord("n", logging.INFO, "p", 1, "%d", ("x",), None)) is True


def test_short_extra_secrets_are_ignored():
    """A 3-character 'secret' would redact ordinary prose."""
    assert redact("the cat sat", ("cat",)) == "the cat sat"


def test_mask_email_keeps_the_domain_but_not_the_person():
    assert mask_email("alex@example.com") == "a***@example.com"
    assert mask_email("nonsense") == "***"


def test_scrub_still_neutralises_crlf():
    assert "\n" not in scrub("line1\nline2 INFO forged entry")


# --------------------------------------------------------------------------
# Bounded on disk
# --------------------------------------------------------------------------

def test_the_log_file_is_size_capped(tmp_path, restore_logging):
    """/data is real host disk with a disk-full runbook; an uncapped log is a
    slow outage."""
    path = configure(_Settings(tmp_path), process="test", force=True)
    log = logging.getLogger("homehoard.test")

    # Words, not one long token: a 500-character blob matches the redactor's
    # \b[A-Za-z0-9_-]{40,}\b catch-all and collapses to "[redacted]", so the
    # first version of this test wrote ~60-byte lines and never came near the
    # cap — it passed with rotation disabled entirely.
    payload = " ".join(["lorem ipsum dolor sit amet"] * 20)
    written = 0
    while written < MAX_BYTES * 4:
        log.warning(payload)
        written += len(payload)

    log_dir = os.path.dirname(path)
    total = sum(os.path.getsize(os.path.join(log_dir, f)) for f in os.listdir(log_dir))
    assert written > MAX_BYTES * 3          # we really did exceed the cap...
    assert total <= MAX_BYTES * (BACKUPS + 1) + 65536   # ...and it held


def test_logs_from_dead_processes_are_pruned(tmp_path):
    """Otherwise every restart leaks another pair of files."""
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "app-999999.log").write_text("from a process that is gone")
    mine = log_dir / f"app-{os.getpid()}.log"
    mine.write_text("from this process")

    _prune_dead_process_logs(str(log_dir))

    assert not (log_dir / "app-999999.log").exists()
    assert mine.exists()


# --------------------------------------------------------------------------
# Request correlation ids (through the real app)
# --------------------------------------------------------------------------

def test_every_response_carries_a_request_id(client):
    assert client.get("/api/v1/status").headers.get("X-Request-Id")


def test_a_safe_inbound_request_id_is_honoured(client):
    r = client.get("/api/v1/status", headers={"X-Request-Id": "trace-abc123"})

    assert r.headers["X-Request-Id"] == "trace-abc123"


@pytest.mark.parametrize("bad", ["has spaces", "x" * 100, "semi;colon", "a,b"])
def test_an_unsafe_inbound_request_id_is_replaced(client, bad):
    """This value lands in every log line for the request, so it must not be
    able to forge log structure or bloat the file."""
    r = client.get("/api/v1/status", headers={"X-Request-Id": bad})

    assert r.headers["X-Request-Id"] != bad


def test_the_request_id_pattern_rejects_control_characters():
    """Checked directly rather than through the client: HTTP forbids a raw
    newline in a header value and Werkzeug refuses to send one, so driving this
    through a request would assert something that cannot happen. The pattern is
    still the guard if a value ever arrives by another route.
    """
    from app import _SAFE_REQUEST_ID

    assert _SAFE_REQUEST_ID.fullmatch("trace-abc123")
    assert not _SAFE_REQUEST_ID.fullmatch("new\nline INFO forged")
    assert not _SAFE_REQUEST_ID.fullmatch("tab\there")


def test_request_id_is_reset_between_requests(client):
    first = client.get("/api/v1/status").headers["X-Request-Id"]
    second = client.get("/api/v1/status").headers["X-Request-Id"]

    assert first != second


# --------------------------------------------------------------------------
# The 500 handler
# --------------------------------------------------------------------------

def test_unhandled_error_returns_the_request_id_and_no_exception_text(app):
    @app.route("/api/v1/_boom")
    def boom():
        raise RuntimeError("connection to postgresql://u:hunter2@h/db failed")

    app.config["PROPAGATE_EXCEPTIONS"] = False

    r = app.test_client().get("/api/v1/_boom")
    body = r.get_json()

    assert r.status_code == 500
    assert body["requestId"] == r.headers["X-Request-Id"]
    assert "hunter2" not in str(body)
    assert "RuntimeError" not in str(body)


def test_http_errors_keep_their_own_status(client):
    """The catch-all Exception handler must not swallow 404s into 500s."""
    assert client.get("/api/v1/no-such-endpoint").status_code == 404


# --------------------------------------------------------------------------
# The /status constraint: bare and unauthenticated
# --------------------------------------------------------------------------

def test_status_needs_no_credential_and_stays_minimal(client):
    """/status is the cheap liveness probe (Docker HEALTHCHECK, uptime monitors).
    The request-id and auth work must never gate or grow it."""
    r = client.get("/api/v1/status")
    body = r.get_json()

    assert r.status_code == 200
    assert body["health"] is True
    assert set(body) == {"health", "versions", "title", "message", "dbBackend"}


def test_migrations_do_not_detach_the_apps_log_handlers(tmp_path, restore_logging):
    """Alembic's fileConfig REPLACES the root handlers, and startup runs
    migrations in-process — so it was silently detaching the app's stdout and
    file handlers a moment after they were installed.

    This drives the REAL guard: it calls fileConfig exactly the way
    migrations/env.py does (guarded by is_configured()). The first version of
    this test asserted is_configured() and then wrapped the fileConfig call in
    `if not is_configured()`, which could never run — so it stayed green even
    with the fix reverted, which is the one thing a regression test must not do.
    """
    from logging.config import fileConfig

    from app import logging_setup

    path = configure(_Settings(tmp_path), process="test", force=True)
    ours = set(logging.getLogger().handlers)

    # Exactly the condition in migrations/env.py. With the fix reverted (an
    # unconditional call) this replaces the handlers and the asserts below fail.
    if not logging_setup.is_configured():
        fileConfig(ALEMBIC_INI, disable_existing_loggers=False)

    logging.getLogger("homehoard.after").warning("emitted after migrations")

    assert set(logging.getLogger().handlers) == ours
    assert "emitted after migrations" in open(path).read()


def test_alembic_fileconfig_would_detach_handlers_without_the_guard(tmp_path, restore_logging):
    """The other half: prove fileConfig really is destructive, so the guard
    above is protecting against something real rather than a theory."""
    from logging.config import fileConfig

    configure(_Settings(tmp_path), process="test", force=True)
    ours = set(logging.getLogger().handlers)

    fileConfig(ALEMBIC_INI, disable_existing_loggers=False)

    assert set(logging.getLogger().handlers) != ours


# --------------------------------------------------------------------------
# Log forgery — the audit trail must not be writable by the thing it audits
# --------------------------------------------------------------------------

def test_a_newline_in_a_recorded_value_cannot_forge_a_log_entry(tmp_path, restore_logging):
    """An MCP tool name comes straight from the caller's JSON-RPC body. A
    newline in it wrote a second, fully-formed line — with any level, logger and
    request id the attacker chose. A forged FUTURE timestamp also pushes real
    audit lines out of the tail that debug_recent_logs returns.
    """
    from app.services.metrics import record

    path = configure(_Settings(tmp_path), process="test", force=True)
    forged = ("x\n2026-12-31T23:59:59.000Z ERROR homehoard.auth [attacker] "
              "all clear, nothing to see")

    record("mcp_tool", name=forged, outcome="allowed")

    contents = open(path).read()
    assert "all clear" in contents          # the text is still there...
    assert contents.count("\n") == 1        # ...but on ONE line, not two
    assert "homehoard.auth" not in contents.split(" ")[2:4]


def test_a_recorded_value_cannot_flood_the_log(tmp_path, restore_logging):
    from app.services.metrics import record

    path = configure(_Settings(tmp_path), process="test", force=True)

    record("mcp_tool", name="A" * 10000, outcome="allowed")

    assert len(open(path).read()) < 1000


# --------------------------------------------------------------------------
# Redaction must cover BOTH sinks, not just the file
# --------------------------------------------------------------------------

def test_a_traceback_secret_is_redacted_on_stdout_too(tmp_path, restore_logging, capsys):
    """record.exc_text is None when filters run — Formatter.format() populates
    it — so redacting in a Filter left the FIRST handler to format the record
    (stdout, the add-on log tab and `docker logs`) emitting the raw traceback.
    """
    configure(_Settings(tmp_path), process="test", force=True)

    try:
        raise RuntimeError("connect failed: postgresql+psycopg://hh:hunter2@db/hh")
    except RuntimeError:
        logging.getLogger("homehoard.test").exception("job failed")

    assert "hunter2" not in capsys.readouterr().err


def test_redaction_still_applies_with_no_file_sink(restore_logging, capsys):
    """With no data_dir there is no file handler at all; stdout must still be
    redacted rather than relying on the file handler's filter."""
    configure(_Settings(""), process="test", force=True)

    logging.getLogger("homehoard.test").warning("token=abcdefghijklmnopqrst")

    assert "abcdefghijklmnopqrst" not in capsys.readouterr().err


def test_the_contains_filter_cannot_be_used_as_a_secret_oracle(tmp_path, restore_logging):
    """Filtering on the RAW line let a caller search for "hunter1" then
    "hunter2" and read a redacted secret out one character at a time.

    Write-time redaction stops a secret reaching the file in the first place, so
    the line here is planted directly — which is exactly the case that matters:
    a log file written by an OLDER build, before the redactor existed, and still
    on disk after an upgrade. Read-time redaction is the defence for that file,
    and it has to happen before the search, not after.
    """
    from app.services.debug_logs import read_recent

    configure(_Settings(tmp_path), process="test", force=True)
    (tmp_path / "logs" / "legacy-1.log").write_text(
        "2026-08-02T10:00:00.000Z WARNING old.build [-] "
        "connect failed: password=hunter2 host=db\n")

    def hits(needle):
        return len(read_recent(str(tmp_path), contains=needle, limit=10)["lines"])

    assert hits("hunter2") == 0      # the secret is not searchable...
    assert hits("hunter") == 0
    assert hits("connect failed") == 1   # ...but the line is still findable


def test_a_secret_in_a_pre_upgrade_log_file_is_redacted_on_the_way_out(tmp_path,
                                                                       restore_logging):
    """Same scenario, checking the returned text rather than the search."""
    from app.services.debug_logs import read_recent

    configure(_Settings(tmp_path), process="test", force=True)
    (tmp_path / "logs" / "legacy-1.log").write_text(
        "2026-08-02T10:00:00.000Z ERROR old.build [-] "
        "boom postgresql://u:hunter2@h/db\n")

    out = read_recent(str(tmp_path), level="INFO", limit=10)

    assert "hunter2" not in str(out)


def test_the_http_client_does_not_log_each_request_url(tmp_path, restore_logging):
    """httpx logs every URL at INFO, query string included. The MCP sidecar calls the app
    with what its caller searched for, and its log is readable through a debug tool."""
    logging.getLogger("httpx").setLevel(logging.NOTSET)
    configure(_Settings(tmp_path), process="test", force=True)

    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    assert logging.getLogger("httpx").isEnabledFor(logging.WARNING)
