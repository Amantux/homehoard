"""The digest's item-visibility policy, pinned cell by cell.

alert_digest's sections each draw their items from digest_items — the one
declared policy in services/alerts.py:

* hidden is NEVER named, in any section, whatever the sender's lock state
  (vault.never_hidden — a notification outlives the session);
* sold appears ONLY in the checkout sections (overdue and due-soon): a
  sold-but-unreturned item is the most urgent overdue case, and the same item
  due back soon is still worth a nudge (deliberate decision, not an oversight);
* archived appears ONLY in warranty-soon: a warranty still expiring on an
  archived item is still named (deliberate decision).

The matrix below plants exactly ONE item that qualifies for exactly ONE
section, in each of the four states (normal/hidden/sold/archived), under both
vault lock states, and asserts name presence, the per-section counts, and the
structured lists against that table. A future digest section that ships with
an ad-hoc filter turns a cell red; the manifest guard at the bottom fails if
the digest grows a section key without a fixture planted here.

The lock dimension is real, not nominal. The unlocked cases set the passphrase
and unlock through the API (the existing idiom), then compute the digest
INSIDE a request context carrying that credential — the exact shape of a
dispatch request, where vault.is_unlocked() is genuinely True while the
digest runs — and assert that runtime state before computing. The locked
cases use a fresh client that has never unlocked; fixtures are function-
scoped (a fresh DB per case), and every case asserts /vault/status plus the
runtime is_unlocked() value, so an unlock cannot leak between cases.

Complements, does not replace, the leak regressions in
test_actionable_digest.py, which stay.
"""
from datetime import datetime, timedelta

import pytest
from flask import g

from app.extensions import db
from app.models import Group, Item, MaintenanceEntry
from app.services import vault
from app.services.alerts import WARRANTY_SOON_DAYS, alert_digest

# Fixed instant — noon is day-stable for any household timezone — so the
# digest's "today" and every planted date are deterministic.
NOW = datetime(2026, 8, 8, 12, 0, 0)
PHRASE = "open sesame"

# One distinctive item name per section fixture. The maintenance fixture
# needs an ENTRY name distinct from its ITEM name: the digest line names both.
SECTION_ITEM_NAME = {
    "checkout": "Cordless Drill",
    "checkout_due": "Ladder",
    "restock": "Detergent Box",
    "warranty": "Electric Kettle",
    "maintenance": "Upright Piano",
}
SECTION_ENTRY_NAME = "Q9 Filter Swap"
BORROWER = "Borrower X"

# digest['counts'] key per section. The matrix parametrizes over this mapping;
# the manifest guard fails if the digest grows a section key that is not here.
SECTION_COUNT_KEY = {
    "checkout": "overdueCheckouts",
    "checkout_due": "checkoutDueSoon",
    "restock": "restock",
    "warranty": "warrantyExpiringSoon",
    "maintenance": "maintenanceOverdue",
}

# The declared policy table: state -> the sections that MUST name the item.
MUST_APPEAR = {
    "normal": set(SECTION_COUNT_KEY),
    "hidden": set(),
    # Deliberate decision, not accident: sold-but-unreturned is the most
    # urgent overdue case, so sold stays visible in checkout ONLY.
    "sold": {"checkout", "checkout_due"},
    # Deliberate decision, not accident: a warranty still expiring on an
    # archived item is still named, so archived stays visible in warranty ONLY.
    "archived": {"warranty"},
}


def _plant(app, gid, section, state):
    """Plant exactly one item qualifying for exactly one section, in `state`.

    States use the db.session idiom from test_actionable_digest
    (hidden=True; sold_date=now; archived=True). The checkout fixtures stay
    checked_out in the sold state — sold-but-unreturned is the cell the
    policy keeps visible ON PURPOSE.
    """
    with app.app_context():
        item = Item(name=SECTION_ITEM_NAME[section], group_id=gid)
        if section == "checkout":
            item.checked_out = True
            item.checked_out_to = BORROWER
            item.checkout_due = NOW - timedelta(days=1)
        elif section == "checkout_due":
            # Inside the due-soon window, strictly after today: due-soon only,
            # never also overdue.
            item.checked_out = True
            item.checked_out_to = BORROWER
            item.checkout_due = NOW + timedelta(days=1)
        elif section == "restock":
            item.min_quantity = 2
            item.quantity = 0
        elif section == "warranty":
            # Tomorrow, inside alerts.WARRANTY_SOON_DAYS — the assert keeps
            # the fixture honest (loudly, not silently out-of-window) if the
            # constant ever shrinks below a day.
            assert timedelta(days=1) <= timedelta(days=WARRANTY_SOON_DAYS), \
                "WARRANTY_SOON_DAYS shrank below one day — revisit this fixture"
            item.lifetime_warranty = False
            item.warranty_expires = NOW + timedelta(days=1)
        # maintenance: the item itself qualifies for nothing; the ENTRY below
        # is what makes it overdue.
        if state == "hidden":
            item.hidden = True
        elif state == "sold":
            item.sold_date = NOW
        elif state == "archived":
            item.archived = True
        db.session.add(item)
        db.session.flush()  # assign item.id for the entry's FK
        entry_id = None
        if section == "maintenance":
            entry = MaintenanceEntry(
                name=SECTION_ENTRY_NAME,
                item_id=item.id,
                scheduled_date=NOW - timedelta(days=1),
                completed_date=None,
            )
            db.session.add(entry)
            db.session.flush()
            entry_id = entry.id
        db.session.commit()
        return item.id, entry_id


def _set_lock_state(auth_client, lock_state):
    """Put the vault in `lock_state` through the API, then PROVE it via
    /vault/status — a case must never run in the wrong lock state. The
    unlocked run uses the existing idiom (set passphrase, unlock); the locked
    run is a fresh client that has never unlocked."""
    if lock_state == "unlocked":
        auth_client.post("/api/v1/vault/passphrase", json={"phrase": PHRASE})
        auth_client.post("/api/v1/vault/unlock", json={"phrase": PHRASE})
    status = auth_client.get("/api/v1/vault/status").get_json()
    assert status["locked"] is (lock_state == "locked"), \
        f"vault is not in the {lock_state!r} state this case asked for"


def _compute(app, auth_client, gid, lock_state):
    """Run alert_digest the way dispatch runs it: inside a REQUEST carrying
    the sender's credential, so an unlocked sender is genuinely unlocked
    while the digest computes — and hidden items still must not appear."""
    credential = auth_client.environ_base["HTTP_AUTHORIZATION"]
    with app.test_request_context(headers={"Authorization": credential}):
        # login_required's own step: an unlock is household-scoped, so the
        # request must carry its group or is_unlocked() reads as locked no
        # matter who is presenting the credential.
        g.current_group = db.session.get(Group, gid)
        assert vault.is_unlocked() is (lock_state == "unlocked"), \
            "runtime lock state leaked into the digest's request"
        return alert_digest(gid, now=NOW)


@pytest.mark.parametrize("lock_state", ["locked", "unlocked"])
@pytest.mark.parametrize("state", ["normal", "hidden", "sold", "archived"])
@pytest.mark.parametrize(
    "section", ["checkout", "checkout_due", "restock", "warranty", "maintenance"])
def test_digest_visibility_matrix(auth_client, app, gid,
                                  section, state, lock_state):
    item_id, entry_id = _plant(app, gid, section, state)
    _set_lock_state(auth_client, lock_state)
    digest = _compute(app, auth_client, gid, lock_state)

    name = SECTION_ITEM_NAME[section]
    should_appear = section in MUST_APPEAR[state]
    text = digest["text"]

    # Name presence, per the declared table.
    if should_appear:
        assert name in text, f"{state}/{section} fixture missing from the text"
    else:
        assert name not in text, f"{state}/{section} fixture leaked into the text"

    # Counts: exactly 1 for the section the policy keeps visible, 0 for every
    # other — a nonzero neighbour means the fixture cross-qualifies or the
    # policy leaks.
    for other, key in SECTION_COUNT_KEY.items():
        expected = 1 if (other == section and should_appear) else 0
        assert digest["counts"][key] == expected, (
            f"counts[{key!r}] != {expected} for state={state} section={section}")

    # The structured lists agree with the text.
    if section == "checkout":
        if should_appear:
            assert f"(to {BORROWER})" in text
            assert digest["overdueCheckouts"] == [
                {"id": item_id, "name": name, "to": BORROWER}]
        else:
            assert BORROWER not in text, "borrower leaked with the item"
            assert digest["overdueCheckouts"] == []
    elif section == "checkout_due":
        if should_appear:
            assert f"(to {BORROWER})" in text
            assert digest["checkoutDueSoon"] == [{
                "id": item_id, "name": name, "to": BORROWER,
                "due": (NOW + timedelta(days=1)).date().isoformat()}]
        else:
            assert BORROWER not in text, "borrower leaked with the item"
            assert digest["checkoutDueSoon"] == []
    elif section == "maintenance":
        if should_appear:
            # The line names BOTH the entry and its item.
            assert SECTION_ENTRY_NAME in text
            assert digest["maintenanceOverdue"] == [{
                "id": entry_id, "name": SECTION_ENTRY_NAME,
                "itemId": item_id,
                "scheduled": (NOW - timedelta(days=1)).date().isoformat()}]
        else:
            assert SECTION_ENTRY_NAME not in text, "entry named without its item"
            assert digest["maintenanceOverdue"] == []
    elif section == "warranty":
        if should_appear:
            assert digest["warrantyExpiringSoon"] == [{
                "id": item_id, "name": name,
                "expires": (NOW + timedelta(days=1)).date().isoformat()}]
        else:
            assert digest["warrantyExpiringSoon"] == []


def test_every_digest_section_has_a_visibility_fixture(auth_client, app, gid):
    """Manifest guard: a new digest section cannot ship uncovered. Every key
    in digest['counts'] must have a planted fixture in the matrix above."""
    with app.app_context():
        digest = alert_digest(gid, now=NOW)
    covered = set(SECTION_COUNT_KEY.values())
    for key in digest["counts"]:
        assert key in covered, \
            f"section {key} has no visibility fixture — plant one"
    # And the mapping stays honest in reverse: no stale section keys.
    for key in covered:
        assert key in digest["counts"], \
            f"visibility map references digest section {key!r} that no longer exists"