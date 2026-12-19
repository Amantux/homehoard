"""Clock-boundary matrix: the local-calendar-day stale-date checks.

The helper (`local_boundaries`) is the single source of truth for the instants
`now` is swept across when pinning the local-calendar-day stale-date checks;
the `clock_boundaries` fixture is its parameterized surface.

At every boundary the stale-date checks must classify exactly as the
household's local calendar day dictates: the day rolls over at local midnight,
not at UTC's, so a due date / warranty expiry / maintenance schedule stored as
UTC midnight flips the overdue / expiring flags exactly at that boundary.
"""
from datetime import date, datetime, timedelta

import pytest

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Group, Item, MaintenanceEntry
from conftest import HOUSEHOLD_TZ, local_boundaries


def _midnight(day: date) -> datetime:
    """A calendar date the way the household stores it: naive UTC midnight."""
    return datetime(day.year, day.month, day.day)


def _clear_group_items(app, gid) -> None:
    """Drop the boundary items seeded inside the loop (children cascade)."""
    with app.app_context():
        for it in db.session.query(Item).filter_by(group_id=gid).all():
            db.session.delete(it)
        db.session.commit()


@pytest.fixture()
def app(tmp_path):
    """The household's own zone (the boundary list's zone) — the zone the
    stale-date checks resolve local today through (app.timeutil.local_zone).
    Overrides this module's conftest app so the swept local dates are the days
    the checks really compare against."""
    class TZConfig(Config):
        DATA_DIR = str(tmp_path)
        DATABASE_URL = f"sqlite:///{tmp_path}/test.db"
        DISABLE_AUTH = False
        SECRET_KEY = "test-jwt-signing-secret-not-a-real-key"
        RATELIMIT_ENABLED = False
        PROXY_HOPS = 0
        WORKER_ENABLED = False  # tests drive job functions directly, no poller thread
        TZ = HOUSEHOLD_TZ

    app = create_app(TZConfig)
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


def test_local_boundaries_are_aware_utc_pairs():
    boundaries = local_boundaries()
    assert isinstance(boundaries, list)
    # One tuple per boundary: local midnight, 23:59/00:01 day edges, year
    # rollover, month first/last, DST start/end.
    assert len(boundaries) == 33
    labels = set()
    for now_utc, local_date, label in boundaries:
        assert isinstance(now_utc, datetime)
        assert now_utc.tzinfo is not None
        assert now_utc.utcoffset() is not None
        assert isinstance(local_date, date)
        assert isinstance(label, str)
        assert label not in labels
        labels.add(label)


def test_clock_boundaries_fixture_parameterizes_now(clock_boundaries):
    boundaries = clock_boundaries
    assert len(boundaries) == 33
    for now_utc, local_date, label in boundaries:
        assert now_utc.tzinfo is not None
        assert now_utc.utcoffset() is not None
        assert isinstance(local_date, date)
        assert isinstance(label, str)


# --- clock-boundary matrix: the local-day stale-date checks -------------------


def test_checkout_overdue_flag_flips_exactly_at_the_local_midnight(clock_boundaries, app, gid):
    """A due date is a calendar date stored at UTC midnight; the overdue flag
    is `due < local today`, so a checked-out item flips to overdue exactly at the
    local midnight that opens the day after its due date."""
    from app.services.alerts import alert_digest

    for now_utc, local_date, label in clock_boundaries:
        with app.app_context():
            db.session.add_all([
                # Due the day before the boundary's local day -> overdue.
                Item(name="Ladder out", group_id=gid, checked_out=True,
                     checkout_due=_midnight(local_date - timedelta(days=1))),
                # Due on the boundary's local day -> still due today, not overdue.
                Item(name="Drill out", group_id=gid, checked_out=True,
                     checkout_due=_midnight(local_date)),
            ])
            db.session.commit()
            digest = alert_digest(gid, now=now_utc)
            assert digest["counts"]["overdueCheckouts"] == 1, label
            assert digest["overdueCheckouts"][0]["name"] == "Ladder out", label
            _clear_group_items(app, gid)


def test_warranty_soon_status_flips_exactly_at_the_local_midnight(clock_boundaries, app, gid):
    """`_warranty_status` reads the stored expiry as a calendar date (UTC
    midnight) and classifies against the household's local day: once the local
    day passes the expiry day the status is `expired`; inside the soon-window it
    is `expiring`; beyond it, `active`."""
    from app.api.reports_registry import _warranty_status

    for now_utc, local_date, label in clock_boundaries:
        with app.app_context():
            group = db.session.get(Group, gid)
            expiring_soon = Item(name="Kettle", group_id=gid, lifetime_warranty=False,
                                 warranty_expires=_midnight(local_date + timedelta(days=30)))
            expired = Item(name="Drill", group_id=gid, lifetime_warranty=False,
                           warranty_expires=_midnight(local_date - timedelta(days=1)))
            far = Item(name="Saw", group_id=gid, lifetime_warranty=False,
                       warranty_expires=_midnight(local_date + timedelta(days=90)))
            db.session.add_all([expiring_soon, expired, far])
            db.session.flush()
            statuses = {i.name: _warranty_status(i, group, now_utc)
                        for i in (expiring_soon, expired, far)}
            db.session.commit()

            assert statuses["Drill"] == "expired", label
            assert statuses["Kettle"] == "expiring", label
            assert statuses["Saw"] == "active", label
            _clear_group_items(app, gid)


def test_maintenance_overdue_flips_exactly_at_the_local_midnight(clock_boundaries, app, gid):
    """A scheduled maintenance date is a calendar date stored at UTC midnight;
    the overdue classification is `scheduled < local today`, so it flips at the
    local midnight opening the day after the schedule."""
    from app.services.alerts import alert_digest

    for now_utc, local_date, label in clock_boundaries:
        with app.app_context():
            item = Item(name="Furnace", group_id=gid)
            db.session.add(item)
            db.session.flush()
            db.session.add_all([
                MaintenanceEntry(item_id=item.id, name="Filter change",
                                 scheduled_date=_midnight(local_date - timedelta(days=1))),
                MaintenanceEntry(item_id=item.id, name="Tune-up",
                                 scheduled_date=_midnight(local_date)),
            ])
            db.session.commit()
            digest = alert_digest(gid, now=now_utc)
            assert digest["counts"]["maintenanceOverdue"] == 1, label
            assert digest["maintenanceOverdue"][0]["name"] == "Filter change", label
            _clear_group_items(app, gid)


def test_completeness_stale_date_rule_flips_at_each_boundary(
        clock_boundaries, app, auth_client, gid, monkeypatch):
    """The completeness surface — the inventory report — carries the warranty
    stale-date rule: an expiry is a calendar date stored at UTC midnight,
    compared against the household's LOCAL today, so the active -> expiring -> expired
    ladder flips exactly at the local-midnight boundaries the fixture sweeps."""
    import app.api.reports_registry as reports

    for now_utc, local_date, label in clock_boundaries:
        monkeypatch.setattr(reports, "utcnow", lambda: now_utc)
        with app.app_context():
            db.session.add_all([
                Item(name="Kettle", group_id=gid, lifetime_warranty=False,
                     warranty_expires=_midnight(local_date + timedelta(days=30))),
                Item(name="Drill", group_id=gid, lifetime_warranty=False,
                     warranty_expires=_midnight(local_date - timedelta(days=1))),
                Item(name="Saw", group_id=gid, lifetime_warranty=False,
                     warranty_expires=_midnight(local_date + timedelta(days=90))),
            ])
            db.session.commit()
        report = auth_client.get("/api/v1/reports/inventory").get_json()
        rows = {r["name"]: r["warrantyStatus"] for r in report["items"]}
        assert rows["Drill"] == "expired", label
        assert rows["Kettle"] == "expiring", label
        assert rows["Saw"] == "active", label
        w = report["summary"]["warranty"]
        assert (w["expired"], w["expiring"], w["active"]) == (1, 1, 1), label
        _clear_group_items(app, gid)


def test_utc_midnight_stored_date_is_never_shifted_against_local_today(
        clock_boundaries, app, gid):
    """Invariant: a date stored as UTC midnight (e.g. 2026-01-01T00:00:00Z) is
    compared as that calendar date against the household's LOCAL today — the stored
    value is never shifted through a zone, and local-today resolution goes through
    the household timezone rather than raw UTC."""
    from app.services.alerts import alert_digest
    from app.timeutil import as_utc, to_local

    for now_utc, local_date, label in clock_boundaries:
        with app.app_context():
            # Local today for the swept instant, resolved via the household zone.
            assert to_local(now_utc).date() == local_date, label
            today = to_local(now_utc).date()
            # Stored at UTC midnight keeps that calendar date (never shifted).
            stored = _midnight(local_date - timedelta(days=1))
            assert as_utc(stored).date() == stored.date(), label
            assert stored.date() < today, label
            db.session.add_all([
                Item(name="Borrowed", group_id=gid, checked_out=True,
                     checkout_due=_midnight(local_date - timedelta(days=1))),
                Item(name="At hand", group_id=gid, checked_out=True,
                     checkout_due=_midnight(local_date)),
            ])
            db.session.commit()
            digest = alert_digest(gid, now=now_utc)
            # The day-before-local-today stored date is stale; the boundary's own
            # local day is not — the flip lands exactly on the local midnight.
            assert digest["counts"]["overdueCheckouts"] == 1, label
            assert digest["overdueCheckouts"][0]["name"] == "Borrowed", label
            _clear_group_items(app, gid)
