"""Snooze filtering on the read paths.

The item list hides snoozed items by default and shows exactly them under
``?snoozed=true``; search always hides them; the detail by id still serves
them (the unsnooze flow and the resurface toast link straight to it).

The frozen instant 2026-03-01T13:00Z is already Mar 2 in Auckland (UTC+13)
but still Mar 1 in UTC — the same instant and zone test_report_dates.py pins —
so the boundary under test is the HOUSEHOLD-local day, not the UTC one: the
dates below would flip if the zone were ignored.
"""
from datetime import datetime, timezone

import pytest

from app.services import report_dates

NOW = datetime(2026, 3, 1, 13, 0, tzinfo=timezone.utc)
# Household-local today (Auckland) is 2026-03-02:
YESTERDAY = "2026-03-01"   # its day has come and gone -> not snoozed
TODAY = "2026-03-02"       # the resurface day itself -> visible again
TOMORROW = "2026-03-03"    # still ahead -> snoozed


@pytest.fixture()
def frozen(app, monkeypatch):
    """Pin the household zone and the clock: local today is 2026-03-02."""
    monkeypatch.setitem(app.config["SETTINGS"].values, "TZ", "Pacific/Auckland")
    monkeypatch.setattr(report_dates, "utcnow", lambda: NOW)


@pytest.fixture()
def made(auth_client, frozen):
    def _made(name, resurface=None, **extra):
        body = {"name": name, **extra}
        if resurface is not None:
            body["resurfaceDate"] = resurface
        return auth_client.post("/api/v1/items", json=body).get_json()
    return _made


def _names(client, **params):
    return [i["name"] for i in
            client.get("/api/v1/items", query_string=params).get_json()["items"]]


def test_list_hides_snoozed_items_unless_asked(auth_client, made, frozen):
    made("Drill", resurface=TOMORROW)
    made("Hammer")

    assert _names(auth_client) == ["Hammer"]
    assert _names(auth_client, snoozed="true") == ["Drill"]


def test_resurface_day_itself_is_visible_again(auth_client, made, frozen):
    """The boundary: the date == household today is NOT snoozed — visible by
    default and absent from the snoozed view."""
    made("Tent", resurface=TODAY)

    assert _names(auth_client) == ["Tent"]
    assert _names(auth_client, snoozed="true") == []


def test_past_resurface_date_is_not_snoozed(auth_client, made, frozen):
    """A date already behind us (e.g. a snooze that expired) reads as normal."""
    made("Lamp", resurface=YESTERDAY)

    assert _names(auth_client) == ["Lamp"]
    assert _names(auth_client, snoozed="true") == []


def test_null_resurface_date_is_never_snoozed(auth_client, made, frozen):
    """NULL-safe exclusion: undated rows must not disappear from the default
    list — a bare ``<`` comparison against the boundary would drop them."""
    made("Plain")
    made("Also plain")

    assert _names(auth_client) == ["Also plain", "Plain"]
    assert _names(auth_client, snoozed="true") == []


def test_filter_composes_with_q_and_include_archived(auth_client, made, frozen):
    made("Blue Widget", resurface=TOMORROW)
    made("Red Widget")
    made("Old Widget", resurface=TOMORROW, archived=True)

    # q matches all three; the default list keeps only the unsnoozed one —
    # archived or not, the snooze rule applies on top of includeArchived.
    assert _names(auth_client, q="widget") == ["Red Widget"]
    assert _names(auth_client, q="widget", includeArchived="true") == ["Red Widget"]
    # The snoozed view keeps its own archived rule: includeArchived lets the
    # archived snoozed item through too.
    assert _names(auth_client, q="widget", snoozed="true") == ["Blue Widget"]
    assert _names(auth_client, q="widget", snoozed="true",
                  includeArchived="true") == ["Blue Widget", "Old Widget"]


def test_search_hides_snoozed_items(auth_client, made, frozen):
    made("Winter Coat", resurface=TOMORROW)
    made("Rain Coat")

    names = [r["name"] for r in auth_client.get("/api/v1/search?q=coat").get_json()["results"]]
    assert "Rain Coat" in names
    assert "Winter Coat" not in names


def test_item_detail_still_serves_a_snoozed_item(auth_client, made, frozen):
    """The detail by id does not filter on snooze: the unsnooze flow and the
    resurface toast link straight to the item."""
    it = made("Headlamp", resurface=TOMORROW)

    r = auth_client.get(f"/api/v1/items/{it['id']}")
    assert r.status_code == 200
    assert r.get_json()["resurfaceDate"] == "2026-03-03T00:00:00+00:00"