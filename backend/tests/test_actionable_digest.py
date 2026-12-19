"""The notifier digest is actionable: it names what to do AND links where to do it.

Rules pinned here:
* tap-through links appear only when PUBLIC_URL is configured (the server can't
  know its browser-facing URL under ingress otherwise), and use hash routes;
* checked-out items due back within CHECKOUT_DUE_SOON_DAYS are their own
  section — disjoint from overdue, sorted by due, capped at 10 names.

The hidden-item and shape guarantees that used to be pinned here live once in
test_attention_agreement.py, which feeds one household through the digest,
/ha/summary and the MCP tools together — a cross-surface agreement test
subsumes per-surface copies of the same assertion (and checks more contexts:
dispatch runs the digest inside an unlocked request, which the old direct-call
tests could not).
"""
from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models import Group
from app.services.alerts import (CHECKOUT_DUE_SOON_DAYS, alert_digest,
                                 local_today)


def _gid(app):
    with app.app_context():
        return db.session.query(Group).first().id


# A fixed instant, so the digest never reads a moving clock. Dues are derived
# from the household-LOCAL date of this instant — the very function
# alert_digest uses for "today" — never hardcoded calendar days: no midnight
# flakes, no second definition of the day.
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
TODAY = local_today(NOW)


def test_digest_includes_low_consumables_with_amounts(auth_client, app, make_item):
    make_item("AA batteries", quantity=1, minQuantity=4, targetQuantity=12)
    gid = _gid(app)

    with app.app_context():
        digest = alert_digest(gid)

    assert digest["isEmpty"] is False
    assert "AA batteries" in digest["text"]
    assert "11" in digest["text"], "no suggested amount — not actionable"
    assert digest["counts"]["restock"] == 1


def test_links_appear_only_when_public_url_is_set(auth_client, app, make_item):
    make_item("AA batteries", quantity=1, minQuantity=4)
    gid = _gid(app)

    with app.app_context():
        plain = alert_digest(gid)
        app.config["PUBLIC_URL"] = "https://ha.example/api/hassio_ingress/tok"
        linked = alert_digest(gid)
        app.config["PUBLIC_URL"] = ""

    assert "https://" not in plain["text"], "invented a link with no base URL"
    assert "https://ha.example/api/hassio_ingress/tok/#/restock" in linked["text"]


# ---- due-soon checkouts -----------------------------------------------------

def _lend(make_item, auth_client, name, due, person="Alex"):
    item = make_item(name)
    auth_client.post(
        f"/api/v1/items/{item['id']}/checkout",
        json={"person": person, "due": due.isoformat() if due else None},
    )
    return item


def test_checkout_due_soon_is_its_own_digest_section(auth_client, app, make_item):
    """Due in 2 days: warned about, NOT overdue, and empty is False on its own."""
    today = TODAY
    _lend(make_item, auth_client, "Hammer", today + timedelta(days=2), person="Alex")

    with app.app_context():
        app.config["PUBLIC_URL"] = "https://hh.example"
        digest = alert_digest(_gid(app), now=NOW)
        app.config["PUBLIC_URL"] = ""

    assert digest["counts"]["checkoutDueSoon"] == 1
    assert digest["counts"]["overdueCheckouts"] == 0
    assert digest["overdueCheckouts"] == []
    assert digest["isEmpty"] is False, "due-soon alone must not read as 'nothing to report'"
    assert (f"Due back within {CHECKOUT_DUE_SOON_DAYS} days (1): "
            "Hammer (to Alex).") in digest["text"]
    assert "https://hh.example/#/checkouts" in digest["text"]


def test_checkout_due_soon_window_is_inclusive_at_both_ends(auth_client, app, make_item):
    """Due today and due exactly N days out are inside the window."""
    today = TODAY
    _lend(make_item, auth_client, "Due Today", today)
    _lend(make_item, auth_client, "Due Edge", today + timedelta(days=CHECKOUT_DUE_SOON_DAYS))

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert digest["counts"]["checkoutDueSoon"] == 2
    assert digest["counts"]["overdueCheckouts"] == 0


def test_checkout_beyond_the_window_is_not_alerted(auth_client, app, make_item):
    today = TODAY
    _lend(make_item, auth_client, "Far Lend",
             today + timedelta(days=CHECKOUT_DUE_SOON_DAYS + 1))

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert digest["counts"]["checkoutDueSoon"] == 0
    assert digest["counts"]["overdueCheckouts"] == 0
    assert "Far Lend" not in digest["text"]
    assert digest["isEmpty"] is True


def test_checkout_due_yesterday_is_overdue_only(auth_client, app, make_item):
    """The two sections are disjoint: an overdue item is never also due-soon."""
    today = TODAY
    _lend(make_item, auth_client, "Late Lend", today - timedelta(days=1))

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert digest["counts"]["overdueCheckouts"] == 1
    assert digest["counts"]["checkoutDueSoon"] == 0
    assert "Overdue for return (1): Late Lend (to Alex)." in digest["text"]
    assert "Due back within" not in digest["text"]


def test_checkout_due_soon_array_is_sorted_by_due(auth_client, app, make_item):
    today = TODAY
    later = _lend(make_item, auth_client, "Later Lend", today + timedelta(days=3), person="Cara")
    sooner = _lend(make_item, auth_client, "Sooner Lend", today + timedelta(days=1), person="Bo")

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    entries = digest["checkoutDueSoon"]
    assert [e["name"] for e in entries] == ["Sooner Lend", "Later Lend"]
    assert entries[0] == {"id": sooner["id"], "name": "Sooner Lend",
                          "to": "Bo", "due": (today + timedelta(days=1)).isoformat()}
    assert entries[1] == {"id": later["id"], "name": "Later Lend",
                          "to": "Cara", "due": (today + timedelta(days=3)).isoformat()}


def test_checkout_due_soon_names_and_array_cap_at_ten(auth_client, app, make_item):
    """11 due-soon items: counts is the true total, the line and the array cap
    at 10. Distinct times on one date make the due-sort deterministic."""
    today = TODAY
    for h in range(11):
        _lend(make_item, auth_client, f"Tool {h:02d}",
              datetime(today.year, today.month, today.day, h), person="Bo")

    with app.app_context():
        digest = alert_digest(_gid(app), now=NOW)

    assert digest["counts"]["checkoutDueSoon"] == 11
    assert [e["name"] for e in digest["checkoutDueSoon"]] == [f"Tool {h:02d}" for h in range(10)]
    assert "Due back within 3 days (11):" in digest["text"]
    line = next(ln for ln in digest["text"].splitlines()
                if ln.startswith("Due back within"))
    for h in range(10):
        assert f"Tool {h:02d}" in line
    assert "Tool 10" not in line, "the 11th name belongs to the count, not the line"