"""Hidden-item gauntlet: no digest section, and no surface built on it, names a
hidden item — whatever the lock state of the session asking.

The digest leaves the machine (a push to a phone, HA sensor attributes and the
recorder) and outlives any unlock, so every section reads through
vault.never_hidden / include_hidden=False. Each section gets a HIDDEN trap
that qualifies for it and a visible twin that is otherwise identical: the trap
proves the filter, the twin proves the section fired and the filter does not
over-exclude. The run happens twice — a locked app context, and a dispatch
request carrying a credential that really has unlocked the vault (proven before
the run) — and the same traps are checked against the HA summary and the
in-app Attention report, which both draw on the same sections.

The manifest guard fails a digest section added later without a trap here.
"""
from datetime import datetime, time, timedelta, timezone

import pytest

from app.extensions import db
from app.models import Group, Item, MaintenanceEntry
from app.services.alerts import alert_digest

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)  # noon: day-stable in any zone
TODAY = NOW.date()

# Section key -> (hidden trap names, visible twin name). A trap lists every
# string that must never reach a phone: item name, borrower, job name.
TRAPS = {
    "overdueCheckouts": (["Vault Spy Projector", "Cousin Vincent"], "Visible Garden Hose"),
    "checkoutDueSoon": (["Vault Night Scope", "Uncle Ulrich"], "Visible Hedge Trimmer"),
    "restock": (["Secret Refill"], "AA Batteries"),
    "warrantyExpiringSoon": (["Hidden Warranty Widget"], "Visible Warranty Widget"),
    "maintenanceOverdue": (["Hidden Boiler", "Secret Service Call"], "Visible Service Call"),
    "expiringSoon": (["Vault Truffle Oil"], "Visible Pantry Milk"),
}


def _midnight(day):
    return datetime.combine(day, time.min)


def _plant(app, gid):
    with app.app_context():
        def add(name, hidden, **kw):
            item = Item(name=name, group_id=gid, hidden=hidden, **kw)
            db.session.add(item)
            return item

        for hidden, name, person in ((True, "Vault Spy Projector", "Cousin Vincent"),
                                     (False, "Visible Garden Hose", "Neighbor Ned")):
            add(name, hidden, checked_out=True, checked_out_to=person,
                checkout_due=_midnight(TODAY - timedelta(days=2)))
        for hidden, name, person in ((True, "Vault Night Scope", "Uncle Ulrich"),
                                     (False, "Visible Hedge Trimmer", "Aunt Ada")):
            add(name, hidden, checked_out=True, checked_out_to=person,
                checkout_due=_midnight(TODAY + timedelta(days=1)))
        add("Secret Refill", True, quantity=0, min_quantity=2)
        add("AA Batteries", False, quantity=1, min_quantity=4)
        for hidden, name in ((True, "Hidden Warranty Widget"),
                             (False, "Visible Warranty Widget")):
            add(name, hidden, warranty_expires=_midnight(TODAY + timedelta(days=10)))
        for hidden, name in ((True, "Vault Truffle Oil"),
                             (False, "Visible Pantry Milk")):
            add(name, hidden, expires_on=_midnight(TODAY + timedelta(days=5)))
        boiler = add("Hidden Boiler", True)
        furnace = add("Visible Furnace", False)
        db.session.flush()
        db.session.add_all([
            MaintenanceEntry(name="Secret Service Call", item_id=boiler.id,
                             scheduled_date=_midnight(TODAY - timedelta(days=5))),
            MaintenanceEntry(name="Visible Service Call", item_id=furnace.id,
                             scheduled_date=_midnight(TODAY - timedelta(days=5))),
        ])
        db.session.commit()


@pytest.fixture()
def frozen(monkeypatch):
    import app.api.ha as ha_api
    import app.api.reports_registry as reports_api
    import app.services.alerts as alerts
    import app.services.report_dates as report_dates
    for module in (alerts, ha_api, reports_api, report_dates):
        monkeypatch.setattr(module, "utcnow", lambda: NOW)


def _unlock(auth_client):
    auth_client.post("/api/v1/vault/passphrase", json={"phrase": "open sesame"})
    assert auth_client.post("/api/v1/vault/unlock",
                            json={"phrase": "open sesame"}).status_code == 200
    # Prove the unlock took: without it the "unlocked" run passes vacuously.
    assert "Secret Refill" in auth_client.get("/api/v1/restock").get_data(as_text=True)


def _assert_no_trap(label, blob):
    for needles, _twin in TRAPS.values():
        for needle in needles:
            assert needle not in blob, f"{label} leaked a hidden item: {needle!r}"


def test_every_digest_section_never_names_a_hidden_item(app, auth_client, gid, frozen):
    _plant(app, gid)
    with app.app_context():
        locked = alert_digest(gid)
    _unlock(auth_client)
    r = auth_client.post("/api/v1/notifiers/dispatch")
    assert r.status_code == 200
    unlocked = r.get_json()["digest"]

    for label, digest in (("locked digest", locked), ("unlocked dispatch", unlocked)):
        _assert_no_trap(label, digest["text"])
        _assert_no_trap(label, repr({k: v for k, v in digest.items() if k != "text"}))
        for section, (_needles, twin) in TRAPS.items():
            assert twin in digest["text"], f"{label}: {section} lost its visible twin"
            assert digest["counts"][section] == 1, (label, section)
            if isinstance(digest.get(section), list):
                assert len(digest[section]) == 1, (label, section)
    # never_hidden is unconditional: the lock state changes nothing.
    assert locked == unlocked


def test_surfaces_built_on_the_digest_never_name_a_hidden_item(app, auth_client, gid, frozen):
    """The HA summary (sensor attributes, the recorder, the daily-digest
    blueprint) and the in-app Attention report, asked by an UNLOCKED session."""
    _plant(app, gid)
    _unlock(auth_client)
    summary = auth_client.get("/api/v1/ha/summary").get_data(as_text=True)
    attention = auth_client.get("/api/v1/reports/attention").get_data(as_text=True)
    for label, blob in (("ha summary", summary), ("attention report", attention)):
        _assert_no_trap(label, blob)
        for twin in ("Visible Garden Hose", "Visible Hedge Trimmer", "AA Batteries",
                     "Visible Warranty Widget", "Visible Service Call",
                     "Visible Pantry Milk"):
            assert twin in blob, f"{label} lost its visible twin {twin!r}"


def test_manifest_guard_no_digest_section_without_a_trap(app, auth_client, gid):
    """A new digest section must plant a hidden trap in TRAPS before it ships."""
    with app.app_context():
        digest = alert_digest(db.session.query(Group).first().id, now=NOW)
    sections = ({k for k, v in digest.items() if isinstance(v, list)}
                | set(digest["counts"]))
    uncovered = sorted(sections - set(TRAPS))
    assert not uncovered, "; ".join(
        f"digest section {name} has no hidden trap in TRAPS - plant one"
        for name in uncovered)
