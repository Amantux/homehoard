"""Completeness guard for per-row reasons: every emitted row explains itself,
and no reason's params can contradict the filter that selected it.

Where test_reasons.py pins the registry and each source's own test file pins
one example, this suite is the invariant. For every rule-selected source it
recomputes INDEPENDENTLY of the backend code which rows the source's filter
must select from the seeded fixtures, then asserts:

* the emitted set is exactly the expected set — a row the filter should have
  selected but didn't fails just as loudly as a row without a reason;
* every emitted row carries a reason whose rule is registered for that source
  in SOURCE_RULES;
* the reason's params satisfy the rule's consistency check, recomputed here
  from the row's own fields — never by calling the backend's own validators.

The filters recomputed here are the real ones in the code (the code is
authoritative):

* low stock (services/restock.py): on_hand <= threshold INCLUSIVE, and the
  item neither archived nor sold;
* digest warranty (services/alerts.py): today <= expires <= today +
  WARRANTY_SOON_DAYS, a calendar-day comparison against the household's local
  today — already-expired items fall below the lower bound and stay out;
* digest overdue checkouts / maintenance: date < today, STRICT — due/scheduled
  today is not yet overdue;
* HA summary warranty: today <= expires <= today + _EXPIRING_WINDOW_DAYS (90);
* item expiry, digest and HA summary alike (services/alerts.py): expired
  (expires < today, STRICT — the expiry day itself is expiring) or
  today <= expires <= today + EXPIRING_SOON_DAYS, with something left
  (quantity > 0 or never counted);
* report warranty branches (api/reports_registry.py): expired is an INSTANT
  comparison against utcnow() (the expiry instant has passed); expiring is the
  calendar-day window of _EXPIRING_SOON_DAYS (60) against the local today. An
  expiry stored at today's UTC midnight already counts as expired there; that source
  therefore gets its own drift-stable fixtures (whole days in or out of each
  branch), while the calendar-day sources use midnight-stored dates.

Full-listing sources (the inventory report, the summary's maintenance and
checkout lists) are asserted the other way around: unflagged rows carry NO
reason, every row still serializes, and reasons never add or remove rows.

The registry itself is the last guard: a reason whose params contradict its
rule is unconstructible, so an emitter whose filter and reason drift apart
raises instead of shipping a lying explanation.
"""
import json
from datetime import date, datetime, time, timedelta

import pytest

from app.api.ha import _EXPIRING_WINDOW_DAYS
from app.api.reports_registry import _EXPIRING_SOON_DAYS
from app.extensions import db
from app.models import Item, MaintenanceEntry
from app.services import reasons
from app.services.alerts import EXPIRING_SOON_DAYS, WARRANTY_SOON_DAYS, alert_digest
from app.services.restock import restock_suggestions
from app.timeutil import to_local, utcnow


def _midnight(day):
    """A calendar date stored the way the UI's date inputs store it: UTC
    midnight. The digest/summary compare the stored .date() against the
    household's local today, never shifting the stored value."""
    return datetime.combine(day, time.min)


def _add_item(gid, name, **kw):
    item = Item(name=name, group_id=gid, **kw)
    db.session.add(item)
    return item


# --- rule-selected sources: every row must carry the rule that selected it --


def test_restock_feed_every_low_row_explains_itself(auth_client, app, gid):
    """GET /restock selects by the inclusive low-stock rule, so every row it
    emits must carry below_minimum with the numbers that made it low — and a
    row the rule selects must never be missing."""
    with app.app_context():
        _add_item(gid, "Tape", quantity=4, min_quantity=4)    # AT threshold: low (<=)
        _add_item(gid, "Glue", quantity=1, min_quantity=4)    # below: low
        _add_item(gid, "Above", quantity=5, min_quantity=4)   # above: not low
        _add_item(gid, "Stamp", quantity=0)                   # no policy: never low
        _add_item(gid, "Sold tape", quantity=0, min_quantity=2,
                  sold_date=utcnow().replace(tzinfo=None))    # sold: not low
        _add_item(gid, "Archived glue", quantity=0, min_quantity=2,
                  archived=True)                              # archived: not low
        db.session.commit()

    rows = auth_client.get("/api/v1/restock").get_json()["items"]

    # Selection completeness, recomputed from the seeded rule: at/below the
    # threshold, unsold, unarchived — nothing else.
    assert {r["name"] for r in rows} == {"Tape", "Glue"}
    for r in rows:
        reason = r["reason"]
        assert reason["rule"] in reasons.SOURCE_RULES["restock.items"]
        params = reason["params"]
        # The rule's consistency check, recomputed from the row's own fields:
        # current <= min, INCLUSIVE (at the threshold is still low).
        assert params["current"] <= params["min"]
        assert params["current"] == r["onHand"]
        assert params["min"] == r["threshold"]
    by_name = {r["name"]: r for r in rows}
    assert by_name["Tape"]["reason"] == {
        "rule": "below_minimum", "params": {"min": 4, "current": 4}}
    assert by_name["Glue"]["reason"] == {
        "rule": "below_minimum", "params": {"min": 4, "current": 1}}


def _add_expiring_fixtures(gid, today):
    """Item expiry: 2 days past and today/+5/the window edge qualify; the day
    past the window and an empty carton do not."""
    _add_item(gid, "Old yogurt", expires_on=_midnight(today - timedelta(days=2)))
    _add_item(gid, "Milk", expires_on=_midnight(today))
    _add_item(gid, "Cheese", expires_on=_midnight(today + timedelta(days=5)))
    _add_item(gid, "Jam", expires_on=_midnight(
        today + timedelta(days=EXPIRING_SOON_DAYS)))
    _add_item(gid, "Rice", expires_on=_midnight(
        today + timedelta(days=EXPIRING_SOON_DAYS + 1)))
    _add_item(gid, "Empty carton", quantity=0,
              expires_on=_midnight(today - timedelta(days=1)))


_EXPIRING_NAMES = {"Old yogurt", "Milk", "Cheese", "Jam"}


def _assert_expiry_rows_explain_themselves(rows, source, today):
    """Every expiry row carries the rule its own date earns, recomputed here:
    item_expired (with the whole days since) strictly before today, else
    item_expiring_soon with the window — and `expired` agrees with the rule."""
    assert {r["name"] for r in rows} == _EXPIRING_NAMES
    for row in rows:
        reason = row["reason"]
        assert reason["rule"] in reasons.SOURCE_RULES[source]
        expires = date.fromisoformat(row["expires"])
        assert reason["params"]["expires"] == row["expires"]  # the row's own date
        if expires < today:  # STRICT, recomputed
            assert row["expired"] is True
            assert reason == {"rule": "item_expired", "params": {
                "expires": row["expires"], "daysExpired": (today - expires).days}}
            assert reason["params"]["daysExpired"] >= 1
        else:
            assert row["expired"] is False
            assert reason == {"rule": "item_expiring_soon", "params": {
                "days": EXPIRING_SOON_DAYS, "expires": row["expires"]}}
            assert today <= expires <= today + timedelta(days=EXPIRING_SOON_DAYS)
    by_name = {r["name"]: r for r in rows}
    assert by_name["Old yogurt"]["reason"]["params"]["daysExpired"] == 2
    assert by_name["Milk"]["reason"]["rule"] == "item_expiring_soon"  # the day itself


def test_digest_every_section_row_explains_itself(app, auth_client, gid):
    """All three emitted digest sections plus the low rows: every row carries
    the rule that selected it, with params equal to the filter's own terms.
    Boundary rows (due today, scheduled today, expiring past the window) stay
    OUT, so an emitted param can never contradict why its row is there."""
    now = utcnow()
    with app.app_context():
        today = to_local(now).date()
        # Overdue lends: due yesterday is overdue; due today is not yet; no
        # due date can never be.
        _add_item(gid, "Drill", checked_out=True, checked_out_to="Sam",
                  checkout_due=_midnight(today - timedelta(days=1)))
        _add_item(gid, "Ladder", checked_out=True,
                  checkout_due=_midnight(today))
        _add_item(gid, "Rope", checked_out=True)
        # Warranties: today and +5 are inside [today, today+30]; the day past
        # the window and the already-expired item (below the lower bound) are out.
        _add_item(gid, "Kettle", warranty_expires=_midnight(today))
        _add_item(gid, "Mixer",
                  warranty_expires=_midnight(today + timedelta(days=5)))
        _add_item(gid, "Oven", warranty_expires=_midnight(
            today + timedelta(days=WARRANTY_SOON_DAYS + 1)))
        _add_item(gid, "Old laptop",
                  warranty_expires=_midnight(today - timedelta(days=10)))
        # Maintenance: 2 days past due is overdue; today and the future are not.
        furnace = _add_item(gid, "Furnace")
        db.session.flush()
        db.session.add_all([
            MaintenanceEntry(item_id=furnace.id, name="Filter change",
                             scheduled_date=_midnight(today - timedelta(days=2))),
            MaintenanceEntry(item_id=furnace.id, name="Belt check",
                             scheduled_date=_midnight(today)),
            MaintenanceEntry(item_id=furnace.id, name="Oil change",
                             scheduled_date=_midnight(today + timedelta(days=5))),
        ])
        # Low stock: at the threshold (inclusive) and below; above and
        # policy-less stay out.
        _add_item(gid, "Tape", quantity=4, min_quantity=4)
        _add_item(gid, "Glue", quantity=1, min_quantity=4)
        _add_item(gid, "Stamp", quantity=0)
        _add_expiring_fixtures(gid, today)
        db.session.commit()

        digest = alert_digest(gid, now=now)
        # digest.low rows ARE restock_suggestions() output — the same producer
        # GET /restock serves; the digest passes them through, never re-explains.
        low_rows = restock_suggestions(gid, include_hidden=False)

    # Selection completeness: exactly the rows the real filters select.
    assert digest["counts"] == {"restock": 2, "overdueCheckouts": 1,
                                # Ladder, due today, is due SOON (not overdue).
                                "checkoutDueSoon": 1,
                                "warrantyExpiringSoon": 2,
                                "expiringSoon": len(_EXPIRING_NAMES),
                                "maintenanceOverdue": 1}
    assert digest["isEmpty"] is False
    assert {r["name"] for r in digest["overdueCheckouts"]} == {"Drill"}
    assert {r["name"] for r in digest["warrantyExpiringSoon"]} == {"Kettle", "Mixer"}
    assert {r["name"] for r in digest["maintenanceOverdue"]} == {"Filter change"}
    assert {r["name"] for r in low_rows} == {"Tape", "Glue"}
    assert digest["counts"]["restock"] == len(low_rows)

    # Every row carries a registered rule whose params are the filter's terms,
    # recomputed here independently from the row's own fields.
    for row in digest["overdueCheckouts"]:
        reason = row["reason"]
        assert reason["rule"] in reasons.SOURCE_RULES["digest.overdueCheckouts"]
        # The filter is STRICT: due today is not overdue, so the param can
        # only be a date before the household's today.
        due = date.fromisoformat(reason["params"]["due"])
        assert due == today - timedelta(days=1)
        assert due < today
    warranties = {w["name"]: w for w in digest["warrantyExpiringSoon"]}
    for name, row in warranties.items():
        reason = row["reason"]
        assert reason["rule"] in reasons.SOURCE_RULES["digest.warrantyExpiringSoon"]
        params = reason["params"]
        assert params["days"] == WARRANTY_SOON_DAYS
        assert params["expires"] == row["expires"]  # the row's own date
        expires = date.fromisoformat(params["expires"])
        assert today <= expires <= today + timedelta(days=WARRANTY_SOON_DAYS)
    assert warranties["Kettle"]["reason"]["params"]["expires"] == today.isoformat()
    assert warranties["Mixer"]["reason"]["params"]["expires"] == \
        (today + timedelta(days=5)).isoformat()
    for row in digest["maintenanceOverdue"]:
        reason = row["reason"]
        assert reason["rule"] in reasons.SOURCE_RULES["digest.maintenanceOverdue"]
        params = reason["params"]
        assert params["scheduled"] == row["scheduled"]  # the row's own date
        # STRICT again: scheduled today is not overdue.
        assert date.fromisoformat(params["scheduled"]) < today
    _assert_expiry_rows_explain_themselves(
        digest["expiringSoon"], "digest.expiringSoon", today)
    # digest.low: the pass-through carries the same registered rule and the
    # same inclusive check on the row's own values.
    for row in low_rows:
        reason = row["reason"]
        assert reason["rule"] in reasons.SOURCE_RULES["digest.low"]
        assert reason["params"]["current"] <= reason["params"]["min"]
        assert reason["params"]["current"] == row["onHand"]
        assert reason["params"]["min"] == row["threshold"]


def test_summary_lists_flagged_rows_explain_themselves(app, auth_client, gid):
    """GET /ha/summary: the 90-day warranty list is rule-selected (every row
    explains itself); the maintenance and checkout lists are full listings
    (only flagged rows explain themselves); the low-stock list passes the
    restock reason through."""
    with app.app_context():
        today = to_local(utcnow()).date()
        # Warranties: today and +90 are the window edges (in); +91 is out.
        # +40 is inside 90 but outside 30.
        _add_item(gid, "Today", warranty_expires=_midnight(today))
        _add_item(gid, "Kettle",
                  warranty_expires=_midnight(today + timedelta(days=40)))
        _add_item(gid, "Edge",
                  warranty_expires=_midnight(today + timedelta(days=_EXPIRING_WINDOW_DAYS)))
        _add_item(gid, "Far off",
                  warranty_expires=_midnight(
                      today + timedelta(days=_EXPIRING_WINDOW_DAYS + 1)))
        # Maintenance: 3 days past due is overdue; today and +5 are not.
        furnace = _add_item(gid, "Furnace")
        db.session.flush()
        db.session.add_all([
            MaintenanceEntry(item_id=furnace.id, name="Past due",
                             scheduled_date=_midnight(today - timedelta(days=3))),
            MaintenanceEntry(item_id=furnace.id, name="Today job",
                             scheduled_date=_midnight(today)),
            MaintenanceEntry(item_id=furnace.id, name="Later job",
                             scheduled_date=_midnight(today + timedelta(days=5))),
        ])
        # Checkouts: due 2 days ago is overdue; due today is not; no due date
        # never is.
        _add_item(gid, "Drill", checked_out=True, checked_out_to="Sam",
                  checkout_due=_midnight(today - timedelta(days=2)))
        _add_item(gid, "Due today", checked_out=True,
                  checkout_due=_midnight(today))
        _add_item(gid, "No due date", checked_out=True)
        # Low stock: at the threshold (inclusive) and below; above is not.
        _add_item(gid, "Tape", quantity=4, min_quantity=4)
        _add_item(gid, "Glue", quantity=1, min_quantity=4)
        _add_item(gid, "Above", quantity=5, min_quantity=4)
        _add_expiring_fixtures(gid, today)
        db.session.commit()

        s = auth_client.get("/api/v1/ha/summary").get_json()

    # Warranty list: rule-selected — selection completeness plus every row
    # carrying the 90-day rule with the filter's own terms.
    w = s["warrantiesExpiring"]
    assert {r["name"] for r in w["items"]} == {"Today", "Kettle", "Edge"}
    assert (w["days30"], w["days90"]) == (1, 3)
    for row in w["items"]:
        reason = row["reason"]
        assert reason["rule"] in reasons.SOURCE_RULES["ha.warrantiesExpiring.items"]
        params = reason["params"]
        assert params["days"] == _EXPIRING_WINDOW_DAYS
        assert params["expires"] == row["expires"]  # the row's own date
        expires = date.fromisoformat(params["expires"])
        assert today <= expires <= today + timedelta(days=_EXPIRING_WINDOW_DAYS)

    # Maintenance list: full listing — every open entry serializes; only the
    # overdue one explains itself, with the flag comparison's own day count.
    entries = {e["name"]: e for e in s["maintenance"]["entries"]}
    assert set(entries) == {"Past due", "Today job", "Later job"}
    assert s["maintenance"]["overdue"] == 1
    assert s["maintenance"]["upcoming30"] == 2
    for name, e in entries.items():
        scheduled = date.fromisoformat(e["scheduled"])
        assert e["overdue"] is (scheduled < today)  # STRICT, recomputed
        if e["overdue"]:
            assert name == "Past due"
            reason = e["reason"]
            assert reason["rule"] in reasons.SOURCE_RULES["ha.maintenance.entries"]
            assert reason["params"] == {
                "scheduled": e["scheduled"],
                "daysOverdue": (today - scheduled).days}
            assert reason["params"]["daysOverdue"] >= 1
        else:
            assert "reason" not in e

    # Checkout list: full listing — same pattern; the no-due-date row can
    # never be overdue and never carries a reason.
    checkouts = {c["name"]: c for c in s["checkedOutItems"]}
    assert set(checkouts) == {"Drill", "Due today", "No due date"}
    for name, c in checkouts.items():
        if c["overdue"]:
            assert name == "Drill"
            reason = c["reason"]
            assert reason["rule"] in reasons.SOURCE_RULES["ha.checkedOutItems"]
            due = date.fromisoformat(reason["params"]["due"])
            assert due < today  # STRICT, recomputed
            assert reason["params"]["daysOverdue"] == (today - due).days >= 1
        else:
            assert name in ("Due today", "No due date")
            assert "reason" not in c

    # Expiry list: rule-selected, the digest's own rows (alerts.expiring_row);
    # the expired count is the rows' own flag.
    _assert_expiry_rows_explain_themselves(
        s["expiringSoon"]["items"], "ha.expiringSoon.items", today)
    assert s["expiringSoon"]["count"] == len(_EXPIRING_NAMES)
    assert s["expiringSoon"]["expired"] == 1

    # Low-stock list: rule-selected — every row carries the below_minimum the
    # filter selected it with, on the row's own numbers.
    restock_rows = {r["name"]: r for r in s["restock"]["items"]}
    assert set(restock_rows) == {"Tape", "Glue"}
    assert s["restock"]["count"] == 2
    for name, r in restock_rows.items():
        reason = r["reason"]
        assert reason["rule"] in reasons.SOURCE_RULES["ha.restock.items"]
        params = reason["params"]
        assert params["current"] <= params["min"]  # the inclusive rule
        assert params["current"] == r["onHand"]
    assert restock_rows["Tape"]["reason"] == {
        "rule": "below_minimum", "params": {"min": 4, "current": 4}}
    assert restock_rows["Glue"]["reason"] == {
        "rule": "below_minimum", "params": {"min": 4, "current": 1}}


def test_report_warranty_rows_reason_matches_the_flag(app, auth_client, gid):
    """The inventory report is a full listing: only the warranty-flagged rows
    explain themselves, and each reason's rule matches the status flag built
    in the same branch. The report's branches compare INSTANTS (unlike the
    calendar-day filters elsewhere), so the fixtures sit whole days inside or
    outside each branch — stable regardless of clock drift between seeding
    and the request."""
    with app.app_context():
        now = utcnow()
        _add_item(gid, "Lapsed", warranty_expires=now - timedelta(days=10))
        _add_item(gid, "Soon",
                  warranty_expires=now + timedelta(days=_EXPIRING_SOON_DAYS - 1))
        _add_item(gid, "Just outside",
                  warranty_expires=now + timedelta(days=_EXPIRING_SOON_DAYS + 1))
        _add_item(gid, "Active", warranty_expires=now + timedelta(days=400))
        _add_item(gid, "No warranty")
        _add_item(gid, "Lifetime", lifetime_warranty=True)
        db.session.commit()

        report = auth_client.get("/api/v1/reports/inventory").get_json()

    rows = {r["name"]: r for r in report["items"]}
    # Full listing: every item is there; reasons never add or remove rows.
    assert set(rows) == {"Lapsed", "Soon", "Just outside", "Active",
                         "No warranty", "Lifetime"}
    assert report["summary"]["warranty"] == {"lifetime": 1, "active": 2,
                                             "expiring": 1, "expired": 1,
                                             "none": 1}

    # Expired branch: the reason is the flag's own terms.
    assert rows["Lapsed"]["warrantyStatus"] == "expired"
    assert rows["Lapsed"]["reason"] == {
        "rule": "warranty_expired",
        "params": {"expires": (now - timedelta(days=10)).date().isoformat()}}
    assert rows["Lapsed"]["reason"]["rule"] in \
        reasons.SOURCE_RULES["report.warranty.expired"]

    # Expiring branch: the window and the row's own expiry date.
    assert rows["Soon"]["warrantyStatus"] == "expiring"
    assert rows["Soon"]["reason"] == {
        "rule": "warranty_expiring_soon",
        "params": {"days": _EXPIRING_SOON_DAYS,
                   "expires": (now + timedelta(days=_EXPIRING_SOON_DAYS - 1))
                   .date().isoformat()}}
    assert rows["Soon"]["reason"]["rule"] in \
        reasons.SOURCE_RULES["report.warranty.expiring"]

    # Unflagged statuses: no reason at all — a full listing has no selection
    # rule to report for them.
    for name, status in (("Just outside", "active"), ("Active", "active"),
                         ("No warranty", "none"), ("Lifetime", "lifetime")):
        assert rows[name]["warrantyStatus"] == status
        assert "reason" not in rows[name]


# --- full-listing sources: unflagged rows carry no reason, all serialize ----


def test_full_listing_sources_omit_reason_on_unflagged_rows_but_serialize_every_row(
        auth_client, app, gid):
    """The inventory report and the summary's maintenance/checkout lists list
    everything. Unflagged rows there must carry NO reason key, every row must
    still serialize with its documented shape, and the reasons must not add
    or remove rows."""
    with app.app_context():
        today = to_local(utcnow()).date()
        _add_item(gid, "Plain")  # no warranty: report status "none"
        mixer = _add_item(
            gid, "Mixer",
            warranty_expires=_midnight(today + timedelta(days=120)))  # active
        db.session.flush()
        db.session.add(MaintenanceEntry(
            item_id=mixer.id, name="Upcoming",
            scheduled_date=_midnight(today + timedelta(days=3))))  # not overdue
        _add_item(gid, "Loose", checked_out=True)  # no due date: not overdue
        db.session.commit()

    report = auth_client.get("/api/v1/reports/inventory").get_json()
    summary = auth_client.get("/api/v1/ha/summary").get_json()

    # Report: every row serializes with the documented shape; none flagged.
    assert {r["name"] for r in report["items"]} == {"Plain", "Mixer", "Loose"}
    for r in report["items"]:
        json.dumps(r)  # survives the wire round-trip
        assert {"id", "name", "warrantyStatus", "completeness"} <= set(r)
        assert "reason" not in r

    # Summary: both full lists serialize with exactly their documented keys;
    # the unflagged rows carry no reason.
    entries = summary["maintenance"]["entries"]
    assert [e["name"] for e in entries] == ["Upcoming"]
    for e in entries:
        json.dumps(e)
        assert e["overdue"] is False
        assert "reason" not in e
        assert set(e) == {"id", "name", "itemId", "itemName", "scheduled",
                          "overdue", "snoozedUntil"}
    checkouts = summary["checkedOutItems"]
    assert [c["name"] for c in checkouts] == ["Loose"]
    for c in checkouts:
        json.dumps(c)
        assert c["overdue"] is False
        assert "reason" not in c
        assert set(c) == {"id", "name", "to", "overdue", "daysOverdue", "snoozedUntil"}


# --- the registry is the last guard: contradictions are unconstructible -----


def test_a_reason_contradicting_its_filter_cannot_be_constructed():
    """An emitter whose filter and reason drift apart cannot even build the
    reason. below_minimum is the rule with a cross-field invariant
    (current <= min): a drifted emitter flagging an above-threshold row — or
    one that flipped the inclusive filter to a strict < and then tried to
    explain an above-threshold row — raises instead of shipping a lying
    reason. (The full param-shape matrix lives in test_reasons.py.)"""
    with pytest.raises(ValueError):
        reasons.make_reason(reasons.BELOW_MINIMUM, min=4, current=5)
    # ...and the inclusive boundary itself is constructible: at the threshold
    # IS low, so an emitter that flags it is right, not contradictory.
    assert reasons.make_reason(reasons.BELOW_MINIMUM, min=4, current=4)["params"] == {
        "min": 4, "current": 4}


# --- the guard covers the whole registry ------------------------------------

# The SOURCE_RULES keys this suite exercises, one way or another.
_SUITE_SOURCES = {
    "restock.items",               # GET /restock feed test
    "digest.low",                  # digest test, via restock_suggestions
    "digest.overdueCheckouts",     # digest test
    "digest.warrantyExpiringSoon",
    "digest.maintenanceOverdue",
    "digest.expiringSoon",
    "ha.restock.items",            # summary test
    "ha.warrantiesExpiring.items",
    "ha.maintenance.entries",
    "ha.checkedOutItems",
    "ha.expiringSoon.items",
    "report.warranty.expiring",    # report test
    "report.warranty.expired",
}


def test_the_suite_exercises_every_registered_source():
    """A completeness guard for the guard: a source registered in SOURCE_RULES
    but never asserted here would be a blind spot — an emitter free to drift
    without the suite noticing. Adding a source means covering it here too."""
    assert set(reasons.SOURCE_RULES) == _SUITE_SOURCES