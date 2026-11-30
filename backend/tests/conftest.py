import calendar
from datetime import date, datetime, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest

from app import create_app
from app.config import Config
from app.extensions import db

# ---------------------------------------------------------------------------
# Clock boundaries — the household's local calendar day.
#
# Stale-date checks (checkout overdue, warranty expiring, maintenance overdue)
# compare a calendar date stored as UTC midnight against the household's LOCAL
# today, which app.timeutil.to_local resolves through the configured zone
# (app.timeutil.local_zone). The day rolls over at local midnight, not at UTC
# midnight, so `now` has to be swept across the local clock boundaries.
# ---------------------------------------------------------------------------

HOUSEHOLD_TZ = "America/New_York"
_BOUNDARY_YEAR = 2026


def _zone(tz: tzinfo | str) -> tzinfo:
    """Resolve a zone the way app.timeutil.local_zone does: IANA name ->
    ZoneInfo, blank/unknown -> UTC."""
    if isinstance(tz, tzinfo):
        return tz
    name = str(tz or "").strip()
    if not name or name.upper() == "UTC":
        return timezone.utc
    return ZoneInfo(name)


def local_boundaries(tz: tzinfo | str = HOUSEHOLD_TZ) -> list[tuple[datetime, date, str]]:
    """Every interesting local clock boundary as (now_utc, local_date, label).

    `now_utc` is the boundary instant as an aware UTC datetime — the shape the
    alerts compare through app.timeutil.as_utc. `local_date` is the household
    local calendar day that instant falls on, which is what a UTC-midnight-stored
    date gets compared against. `label` names the boundary.
    """
    zone = _zone(tz)
    out: list[tuple[datetime, date, str]] = []

    def add(label: str, naive_local: datetime, fold: int = 0) -> None:
        now_utc = naive_local.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        out.append((now_utc, now_utc.astimezone(zone).date(), label))

    # Ordinary day rollover: local midnight, the last instant before it (23:59)
    # and the first instant after it (00:01) — the edges the stale-date checks pin.
    add("midnight:2026-06-15", datetime(2026, 6, 15, 0, 0, 0))
    add("last_instant:2026-06-14", datetime(2026, 6, 14, 23, 59, 59))
    add("first_instant:2026-06-15", datetime(2026, 6, 15, 0, 1, 0))

    # Year rollover: the last instant of the boundary year vs the first of the next.
    add("year_last:2026", datetime(2026, 12, 31, 23, 59, 59))
    add("year_first:2027", datetime(2027, 1, 1, 0, 0, 0))

    # Month rollover: first and last day of every month of the boundary year.
    for month in range(1, 13):
        add(f"month_first:{_BOUNDARY_YEAR}-{month:02d}",
            datetime(_BOUNDARY_YEAR, month, 1, 0, 0, 0))
        add(f"month_last:{_BOUNDARY_YEAR}-{month:02d}",
            datetime(_BOUNDARY_YEAR, month, calendar.monthrange(_BOUNDARY_YEAR, month)[1], 23, 59, 59))

    # DST, both directions (US/Eastern): spring-forward and fall-back. The
    # fall-back hour is ambiguous, so the second pass needs fold=1.
    add("dst_spring_forward:2026-03-08", datetime(2026, 3, 8, 1, 59, 59))
    add("dst_spring_forward_after:2026-03-08", datetime(2026, 3, 8, 3, 0, 0))
    add("dst_fall_back:2026-11-01", datetime(2026, 11, 1, 1, 59, 59), fold=0)
    add("dst_fall_back_after:2026-11-01", datetime(2026, 11, 1, 1, 0, 0), fold=1)

    return out


@pytest.fixture(params=[HOUSEHOLD_TZ])
def clock_boundaries(request) -> list[tuple[datetime, date, str]]:
    """`now` swept across the household's local clock boundaries.

    Yields the shared boundary list — one (now_utc, local_date, label) tuple per
    boundary — parameterized over the household timezone.
    """
    return local_boundaries(request.param)


@pytest.fixture()
def app(tmp_path):
    class TestConfig(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        PROXY_HOPS = 0
        WORKER_ENABLED = False  # tests drive job functions directly, no poller thread

    app = create_app(TestConfig)
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def auth_client(client):
    client.post(
        "/api/v1/users/register",
        json={"email": "t@t.com", "password": "password", "name": "T"},
    )
    token = client.post(
        "/api/v1/users/login", json={"username": "t@t.com", "password": "password"}
    ).get_json()["token"]
    client.environ_base["HTTP_AUTHORIZATION"] = token
    return client


@pytest.fixture()
def noauth_app(tmp_path):
    class NoAuthConfig(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = True
        SECRET_KEY = "test-secret-key-that-is-long-enough-32b"
        RATELIMIT_ENABLED = False
        PROXY_HOPS = 0
        WORKER_ENABLED = False  # a live poller would outlive the drop_all below

    app = create_app(NoAuthConfig)
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def gid(app, auth_client):
    """The group the authenticated test client is acting as.

    Resolved through the USER, deliberately: the hand-rolled copies came in two
    flavours — `User(email=...).group_id` and `Group.first().id` — which agree
    only while a test has exactly one household. Once a test registers a second,
    `Group.first()` returns whichever row the DB hands back first, so a
    cross-tenant assertion can quietly check the wrong household."""
    from app.models import User
    with app.app_context():
        return db.session.query(User).filter_by(
            email="t@t.com").first().group_id
