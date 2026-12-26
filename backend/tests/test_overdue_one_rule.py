"""One "overdue / expired" rule, swept across the clock boundaries, on every surface.

Due, scheduled and warranty dates are calendar dates stored as UTC midnight.
Something is past due once the household's LOCAL day has moved past that date
(report_dates.is_past_due) — not from the instant 00:00 UTC of the date. The
instant rule /checkouts, /maintenance, the inventory report and the assistant
used to apply flagged an item overdue on its own due date (and, behind UTC,
from the evening before), while the digest and the HA summary named it a day
later.

Each case freezes one instant — ordinary local day edges, DST changes and a
year rollover, in a zone behind UTC, one ahead of it, and UTC itself — and
plants a checkout, a maintenance job and a warranty dated the local day
before, the local day itself and the day after. Every surface must agree that
only the day-before row is past due.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.extensions import db
from app.models import Item, MaintenanceEntry
from app.services.alerts import alert_digest

NY = "America/New_York"
AKL = "Pacific/Auckland"


def _at(zone, *parts, fold=0):
    """A local wall-clock moment in ``zone`` as an aware UTC instant."""
    return (datetime(*parts, fold=fold, tzinfo=ZoneInfo(zone))
            .astimezone(timezone.utc))


CASES = [
    pytest.param("UTC", datetime(2026, 6, 15, 0, 0, 30, tzinfo=timezone.utc), id="utc-just-after-midnight"),
    pytest.param("UTC", datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc), id="utc-noon"),
    pytest.param("UTC", datetime(2026, 12, 31, 23, 59, 30, tzinfo=timezone.utc), id="utc-year-last-instant"),
    # Behind UTC: 20:00 local is already the next day in UTC.
    pytest.param(NY, _at(NY, 2026, 6, 14, 20, 0), id="ny-evening-is-tomorrow-in-utc"),
    pytest.param(NY, _at(NY, 2026, 6, 15, 0, 0, 30), id="ny-just-after-midnight"),
    pytest.param(NY, _at(NY, 2026, 6, 15, 23, 59, 30), id="ny-last-instant"),
    pytest.param(NY, _at(NY, 2026, 3, 8, 3, 0), id="ny-dst-spring-forward"),
    pytest.param(NY, _at(NY, 2026, 11, 1, 1, 30, fold=1), id="ny-dst-fall-back-second-pass"),
    pytest.param(NY, _at(NY, 2027, 1, 1, 0, 0, 30), id="ny-new-year"),
    # Ahead of UTC: local morning is still the previous day in UTC.
    pytest.param(AKL, _at(AKL, 2026, 6, 15, 8, 0), id="akl-morning-is-yesterday-in-utc"),
    pytest.param(AKL, _at(AKL, 2026, 6, 15, 23, 59, 30), id="akl-last-instant"),
    pytest.param(AKL, _at(AKL, 2026, 4, 5, 2, 30, fold=1), id="akl-dst-ends"),
    pytest.param(AKL, _at(AKL, 2026, 9, 27, 3, 0), id="akl-dst-starts"),
]


def _midnight(day: date) -> datetime:
    """A calendar date the way the UI saves it: naive UTC midnight."""
    return datetime(day.year, day.month, day.day)


@pytest.mark.parametrize(("zone", "now"), CASES)
def test_every_surface_agrees_on_what_is_past_due(app, auth_client, gid, monkeypatch,
                                                   zone, now):
    import app.api.checkout as checkout_api
    import app.api.ha as ha_api
    import app.api.maintenance as maintenance_api
    import app.api.reports_registry as reports_api
    import app.services.ai.agent as agent
    import app.services.report_dates as report_dates

    monkeypatch.setitem(app.config["SETTINGS"].values, "TZ", zone)
    for module in (checkout_api, ha_api, maintenance_api, reports_api, agent,
                   report_dates):
        monkeypatch.setattr(module, "utcnow", lambda: now)

    local_day = now.astimezone(ZoneInfo(zone)).date()
    days = {"before": local_day - timedelta(days=1), "on": local_day,
            "after": local_day + timedelta(days=1)}

    with app.app_context():
        assert report_dates.today_local(gid, now=now) == local_day
        furnace = Item(name="Furnace", group_id=gid)
        db.session.add(furnace)
        db.session.flush()
        for label, day in days.items():
            db.session.add(Item(name=f"Lent {label}", group_id=gid,
                                checked_out=True, checked_out_to="Sam",
                                checkout_due=_midnight(day)))
            db.session.add(Item(name=f"Warranty {label}", group_id=gid,
                                warranty_expires=_midnight(day)))
            db.session.add(MaintenanceEntry(name=f"Job {label}", item_id=furnace.id,
                                            scheduled_date=_midnight(day)))
        db.session.commit()

    with app.app_context():
        digest = alert_digest(gid, now=now)
        assistant = agent.execute_tool(gid, "list_checkouts", {})
    summary = auth_client.get("/api/v1/ha/summary").get_json()
    checkouts = auth_client.get("/api/v1/checkouts").get_json()["items"]
    maintenance = auth_client.get("/api/v1/maintenance").get_json()
    maintenance = maintenance["entries"] if isinstance(maintenance, dict) else maintenance
    report = auth_client.get("/api/v1/reports/inventory").get_json()

    lent = {"Lent before"}
    job = {"Job before"}
    flagged = {
        "digest checkouts": {r["name"] for r in digest["overdueCheckouts"]},
        "digest maintenance": {r["name"] for r in digest["maintenanceOverdue"]},
        "ha checkouts": {r["name"] for r in summary["checkedOutItems"] if r["overdue"]},
        "ha maintenance": {r["name"] for r in summary["maintenance"]["entries"]
                           if r["overdue"]},
        "/checkouts": {r["name"] for r in checkouts if r["overdue"]},
        "/maintenance": {r["name"] for r in maintenance if r["overdue"]},
        "assistant": {r["name"] for r in assistant if r["overdue"]},
        "report attention": {r["name"] for r in report["summary"]["attention"]
                             if "checkout_overdue" in r["reasons"]},
    }
    expected = {
        "digest checkouts": lent, "digest maintenance": job,
        "ha checkouts": lent, "ha maintenance": job,
        "/checkouts": lent, "/maintenance": job, "assistant": lent,
        "report attention": lent,
    }
    assert flagged == expected

    # Due today is due soon, never overdue: the two /checkouts flags stay disjoint.
    due_soon = {r["name"] for r in checkouts if r["dueSoon"]}
    assert due_soon == {"Lent on", "Lent after"}
    assert summary["maintenance"]["overdue"] == 1

    # A warranty ending today is still expiring; it is expired the day after.
    status = {r["name"]: r["warrantyStatus"] for r in report["items"]
              if r["name"].startswith("Warranty")}
    assert status == {"Warranty before": "expired", "Warranty on": "expiring",
                      "Warranty after": "expiring"}
    assert {r["name"] for r in digest["warrantyExpiringSoon"]} == {
        "Warranty on", "Warranty after"}
