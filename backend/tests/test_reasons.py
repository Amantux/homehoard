"""The reason registry: every rule accepts a valid example and rejects a
contradictory one, and SOURCE_RULES stays consistent with the rule constants.

The invariants under test mirror the row sources' real filters (the code is
authoritative): below_minimum is INCLUSIVE because restock_state's low-stock
filter is on_hand <= threshold.
"""
import pytest

from app.services.reasons import (
    BELOW_MINIMUM,
    ITEM_EXPIRED,
    ITEM_EXPIRING_SOON,
    MAINTENANCE_OVERDUE,
    OVERDUE_CHECKOUT,
    RULES,
    SOURCE_RULES,
    WARRANTY_EXPIRED,
    WARRANTY_EXPIRING_SOON,
    make_reason,
)


def test_make_reason_returns_the_documented_shape():
    assert make_reason(BELOW_MINIMUM, min=10, current=4) == {
        "rule": BELOW_MINIMUM,
        "params": {"min": 10, "current": 4},
    }


def test_unknown_rule_raises():
    with pytest.raises(ValueError):
        make_reason("no_such_rule", min=1)
    with pytest.raises(ValueError):
        make_reason(None)
    with pytest.raises(ValueError):
        make_reason(["below_minimum"])


# --- below_minimum -----------------------------------------------------------


def test_below_minimum_accepts_current_at_or_below_min():
    # At the threshold still counts as low: the real filter is <=.
    assert make_reason(BELOW_MINIMUM, min=10, current=10)["params"]["current"] == 10
    make_reason(BELOW_MINIMUM, min=10, current=4)
    make_reason(BELOW_MINIMUM, min=10, current=4.5)  # quantities are floats


@pytest.mark.parametrize("current", [10.5, 11, 100])
def test_below_minimum_rejects_current_above_min(current):
    with pytest.raises(ValueError):
        make_reason(BELOW_MINIMUM, min=10, current=current)


def test_below_minimum_rejects_nan():
    with pytest.raises(ValueError):
        make_reason(BELOW_MINIMUM, min=10, current=float("nan"))


def test_below_minimum_rejects_non_numeric_and_missing_params():
    with pytest.raises(ValueError):
        make_reason(BELOW_MINIMUM, min=10, current="4")
    with pytest.raises(ValueError):
        make_reason(BELOW_MINIMUM, min="10", current=4)
    with pytest.raises(ValueError):
        make_reason(BELOW_MINIMUM, min=True, current=0)  # bool is not a number
    with pytest.raises(ValueError):
        make_reason(BELOW_MINIMUM, min=10)  # missing current
    with pytest.raises(ValueError):
        make_reason(BELOW_MINIMUM, current=4)  # missing min


# --- warranty_expiring_soon --------------------------------------------------


def test_warranty_expiring_soon_accepts_valid():
    assert make_reason(WARRANTY_EXPIRING_SOON, days=30, expires="2026-12-31") == {
        "rule": WARRANTY_EXPIRING_SOON,
        "params": {"days": 30, "expires": "2026-12-31"},
    }


@pytest.mark.parametrize("days", [0, -1, -30, 1.5, "30", True, None])
def test_warranty_expiring_soon_rejects_bad_days(days):
    with pytest.raises(ValueError):
        make_reason(WARRANTY_EXPIRING_SOON, days=days, expires="2026-12-31")


@pytest.mark.parametrize(
    "expires", ["not-a-date", "31-12-2026", "2026-13-01", "2026-02-30", "", None, 20261231]
)
def test_warranty_expiring_soon_rejects_bad_expires(expires):
    with pytest.raises(ValueError):
        make_reason(WARRANTY_EXPIRING_SOON, days=30, expires=expires)


def test_warranty_expiring_soon_rejects_missing_params():
    with pytest.raises(ValueError):
        make_reason(WARRANTY_EXPIRING_SOON, days=30)
    with pytest.raises(ValueError):
        make_reason(WARRANTY_EXPIRING_SOON, expires="2026-12-31")
    with pytest.raises(ValueError):
        make_reason(WARRANTY_EXPIRING_SOON)


# --- warranty_expired ---------------------------------------------------------


def test_warranty_expired_accepts_valid():
    assert make_reason(WARRANTY_EXPIRED, expires="2026-01-01") == {
        "rule": WARRANTY_EXPIRED,
        "params": {"expires": "2026-01-01"},
    }


@pytest.mark.parametrize("expires", ["", "yesterday", "2026-02-30", None, 123])
def test_warranty_expired_rejects_bad_expires(expires):
    with pytest.raises(ValueError):
        make_reason(WARRANTY_EXPIRED, expires=expires)


def test_warranty_expired_rejects_missing_expires():
    with pytest.raises(ValueError):
        make_reason(WARRANTY_EXPIRED)


# --- overdue_checkout / maintenance_overdue -----------------------------------


def test_overdue_checkout_accepts_valid():
    assert make_reason(OVERDUE_CHECKOUT, due="2026-11-30") == {
        "rule": OVERDUE_CHECKOUT,
        "params": {"due": "2026-11-30"},
    }
    make_reason(OVERDUE_CHECKOUT, due="2026-11-30", daysOverdue=1)
    make_reason(OVERDUE_CHECKOUT, due="2026-11-30", daysOverdue=8)


@pytest.mark.parametrize("days_overdue", [0, -1, 1.5, "8", True])
def test_overdue_checkout_rejects_bad_days_overdue(days_overdue):
    with pytest.raises(ValueError):
        make_reason(OVERDUE_CHECKOUT, due="2026-11-30", daysOverdue=days_overdue)


@pytest.mark.parametrize("due", ["", "soon", "30-11-2026", None, 20261130])
def test_overdue_checkout_rejects_bad_due(due):
    with pytest.raises(ValueError):
        make_reason(OVERDUE_CHECKOUT, due=due)


def test_overdue_checkout_rejects_missing_due():
    with pytest.raises(ValueError):
        make_reason(OVERDUE_CHECKOUT)


def test_maintenance_overdue_accepts_valid():
    assert make_reason(MAINTENANCE_OVERDUE, scheduled="2026-11-30") == {
        "rule": MAINTENANCE_OVERDUE,
        "params": {"scheduled": "2026-11-30"},
    }
    make_reason(MAINTENANCE_OVERDUE, scheduled="2026-11-30", daysOverdue=3)


@pytest.mark.parametrize("days_overdue", [0, -1, 1.5, "3", True])
def test_maintenance_overdue_rejects_bad_days_overdue(days_overdue):
    with pytest.raises(ValueError):
        make_reason(MAINTENANCE_OVERDUE, scheduled="2026-11-30",
                    daysOverdue=days_overdue)


@pytest.mark.parametrize("scheduled", ["", "next week", "2026-02-30", None, 20261130])
def test_maintenance_overdue_rejects_bad_scheduled(scheduled):
    with pytest.raises(ValueError):
        make_reason(MAINTENANCE_OVERDUE, scheduled=scheduled)


def test_maintenance_overdue_rejects_missing_scheduled():
    with pytest.raises(ValueError):
        make_reason(MAINTENANCE_OVERDUE)


# --- item_expiring_soon / item_expired ----------------------------------------


def test_item_expiring_soon_accepts_valid():
    assert make_reason(ITEM_EXPIRING_SOON, days=30, expires="2026-12-31") == {
        "rule": ITEM_EXPIRING_SOON,
        "params": {"days": 30, "expires": "2026-12-31"},
    }


@pytest.mark.parametrize("days", [0, -1, 1.5, "30", True, None])
def test_item_expiring_soon_rejects_bad_days(days):
    with pytest.raises(ValueError):
        make_reason(ITEM_EXPIRING_SOON, days=days, expires="2026-12-31")


@pytest.mark.parametrize("expires", ["not-a-date", "2026-02-30", "", None, 20261231])
def test_item_expiring_soon_rejects_bad_expires(expires):
    with pytest.raises(ValueError):
        make_reason(ITEM_EXPIRING_SOON, days=30, expires=expires)


def test_item_expiring_soon_rejects_missing_params():
    with pytest.raises(ValueError):
        make_reason(ITEM_EXPIRING_SOON, days=30)
    with pytest.raises(ValueError):
        make_reason(ITEM_EXPIRING_SOON, expires="2026-12-31")


def test_item_expired_accepts_valid():
    assert make_reason(ITEM_EXPIRED, expires="2026-01-01", daysExpired=3) == {
        "rule": ITEM_EXPIRED,
        "params": {"expires": "2026-01-01", "daysExpired": 3},
    }
    make_reason(ITEM_EXPIRED, expires="2026-01-01")


@pytest.mark.parametrize("days_expired", [0, -1, 1.5, "3", True])
def test_item_expired_rejects_bad_days_expired(days_expired):
    # The expiry day itself is not expired (is_past_due), so 0 contradicts the rule.
    with pytest.raises(ValueError):
        make_reason(ITEM_EXPIRED, expires="2026-01-01", daysExpired=days_expired)


@pytest.mark.parametrize("expires", ["", "yesterday", "2026-02-30", None, 123])
def test_item_expired_rejects_bad_expires(expires):
    with pytest.raises(ValueError):
        make_reason(ITEM_EXPIRED, expires=expires)


def test_item_expired_rejects_missing_expires():
    with pytest.raises(ValueError):
        make_reason(ITEM_EXPIRED, daysExpired=2)


# --- no free text -------------------------------------------------------------


@pytest.mark.parametrize("rule,params", [
    (BELOW_MINIMUM, {"min": 10, "current": 4, "note": "buy more"}),
    (WARRANTY_EXPIRING_SOON, {"days": 30, "expires": "2026-12-31", "text": "hurry"}),
    (WARRANTY_EXPIRED, {"expires": "2026-01-01", "why": "lapsed"}),
    (OVERDUE_CHECKOUT, {"due": "2026-11-30", "extra": 2}),
    (MAINTENANCE_OVERDUE, {"scheduled": "2026-11-30", "text": "service it"}),
    (ITEM_EXPIRING_SOON, {"days": 30, "expires": "2026-12-31", "text": "eat it"}),
    (ITEM_EXPIRED, {"expires": "2026-01-01", "daysExpired": 2, "why": "off"}),
])
def test_unknown_params_are_rejected(rule, params):
    with pytest.raises(ValueError):
        make_reason(rule, **params)


# --- the source map stays consistent ------------------------------------------


def test_source_rules_only_reference_known_rules():
    for source, rules in SOURCE_RULES.items():
        assert rules, f"{source} maps to no rules"
        for rule in rules:
            assert rule in RULES, f"{source} references unknown rule {rule!r}"


def test_every_rule_has_a_real_row_source():
    emitted = {rule for rules in SOURCE_RULES.values() for rule in rules}
    assert emitted == set(RULES)