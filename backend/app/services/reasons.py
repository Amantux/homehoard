"""Structured per-row reasons: why a row shows up in a report or a digest.

Every report/digest row may carry an optional ``reason`` key. Rows are plain
dicts — there is no shared ReportRow schema in the backend yet — and every
row producer follows the same contract, which this module owns:

    {"id": ..., "name": ..., ..., "reason": {"rule": str, "params": dict}}

``reason`` is never free text: ``rule`` is one of the constants below and
``params`` carries only the validated numbers/dates that rule needs, so the
frontend can format a sentence from structured data and the backend can never
ship an arbitrary explanation string. A row with nothing to explain simply
omits the key.

``make_reason(rule, **params)`` is the only way to build one. It validates
the params against the rule's invariant and raises ``ValueError`` on an
unknown rule, a missing or unknown param, or a param that contradicts the
rule. The rule invariants follow the row sources' real filters — the code is
authoritative, not any spec text:

* ``below_minimum`` — the low-stock filter in services/restock.py is
  ``on_hand <= threshold``, INCLUSIVE: at the threshold still counts as low.
  Params: ``min``, ``current`` (both numeric), invariant ``current <= min``.
* ``warranty_expiring_soon`` — Params: ``days`` (positive int window) and
  ``expires`` (ISO date string, ``YYYY-MM-DD``).
* ``warranty_expired`` — Params: ``expires`` (ISO date string).
* ``overdue_checkout`` — Params: ``due`` (ISO date string), optional
  ``daysOverdue`` (int >= 1).
* ``maintenance_overdue`` — Params: ``scheduled`` (ISO date string),
  optional ``daysOverdue`` (int >= 1).
* ``item_expiring_soon`` — an item's own expiry date (``Item.expires_on``:
  food, medicine), not its warranty. Params: ``days`` (positive int window)
  and ``expires`` (ISO date string) — the warranty_expiring_soon shape.
* ``item_expired`` — the expiry day has passed (report_dates.is_past_due:
  the day itself is not expired). Params: ``expires`` (ISO date string),
  optional ``daysExpired`` (int >= 1) — the overdue rules' day-count shape,
  so the sentence never contradicts the flag in a zone behind the household.

``SOURCE_RULES`` maps each row-source key to the rule keys its rows may
carry; it drives the follow-up invariant suite and the docs. A source not
listed there emits no reasons.

Window/threshold constants (``WARRANTY_SOON_DAYS``, ``_EXPIRING_SOON_DAYS``,
min quantities, ...) stay in their owner modules: this module knows rules
and shapes, never policy values.

Dependency direction: services/restock.py, services/alerts.py, api/reports_registry.py
and api/ha.py may import this module; this module imports nothing from them
(stdlib only), so the dependency stays one-way.
"""
from datetime import date

# --- rule keys --------------------------------------------------------------

BELOW_MINIMUM = "below_minimum"
WARRANTY_EXPIRING_SOON = "warranty_expiring_soon"
WARRANTY_EXPIRED = "warranty_expired"
OVERDUE_CHECKOUT = "overdue_checkout"
MAINTENANCE_OVERDUE = "maintenance_overdue"
ITEM_EXPIRING_SOON = "item_expiring_soon"
ITEM_EXPIRED = "item_expired"

RULES = (
    BELOW_MINIMUM,
    WARRANTY_EXPIRING_SOON,
    WARRANTY_EXPIRED,
    OVERDUE_CHECKOUT,
    MAINTENANCE_OVERDUE,
    ITEM_EXPIRING_SOON,
    ITEM_EXPIRED,
)

# --- param validation -------------------------------------------------------


def _is_number(value) -> bool:
    # bool is an int subclass, but True/False are not measurements.
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _is_iso_date(value) -> bool:
    """Rows carry calendar dates as ISO strings (the payload convention
    everywhere: ``date.isoformat()``), so a reason param must be one too —
    JSON-safe by construction."""
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _check_params(rule, params, required, optional):
    for key in sorted(required):
        if key not in params:
            raise ValueError(f"{rule}: missing required param {key!r}")
    allowed = required | optional
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise ValueError(
            f"{rule}: unknown param(s) {', '.join(map(repr, unknown))}; "
            f"allowed: {', '.join(sorted(allowed))}"
        )


def _check_below_minimum(params):
    _check_params(BELOW_MINIMUM, params, {"min", "current"}, set())
    for key in ("min", "current"):
        if not _is_number(params[key]):
            raise ValueError(
                f"{BELOW_MINIMUM}: {key!r} must be a number, "
                f"got {params[key]!r}"
            )
    # ``not (current <= min)`` rather than ``current > min`` so NaN — which
    # compares False both ways — is rejected too. Equality is LOW, matching
    # restock_state's inclusive on_hand <= threshold filter.
    if not (params["current"] <= params["min"]):
        raise ValueError(
            f"{BELOW_MINIMUM}: current must be <= min (the low-stock filter "
            f"is inclusive): current={params['current']!r}, "
            f"min={params['min']!r}"
        )


def _check_warranty_expiring_soon(params):
    _check_params(WARRANTY_EXPIRING_SOON, params, {"days", "expires"}, set())
    if not _is_positive_int(params["days"]):
        raise ValueError(
            f"{WARRANTY_EXPIRING_SOON}: days must be a positive int, "
            f"got {params['days']!r}"
        )
    if not _is_iso_date(params["expires"]):
        raise ValueError(
            f"{WARRANTY_EXPIRING_SOON}: expires must be an ISO date string "
            f"(YYYY-MM-DD), got {params['expires']!r}"
        )


def _check_warranty_expired(params):
    _check_params(WARRANTY_EXPIRED, params, {"expires"}, set())
    if not _is_iso_date(params["expires"]):
        raise ValueError(
            f"{WARRANTY_EXPIRED}: expires must be an ISO date string "
            f"(YYYY-MM-DD), got {params['expires']!r}"
        )


def _check_overdue_checkout(params):
    _check_params(OVERDUE_CHECKOUT, params, {"due"}, {"daysOverdue"})
    if not _is_iso_date(params["due"]):
        raise ValueError(
            f"{OVERDUE_CHECKOUT}: due must be an ISO date string "
            f"(YYYY-MM-DD), got {params['due']!r}"
        )
    if "daysOverdue" in params and not _is_positive_int(params["daysOverdue"]):
        raise ValueError(
            f"{OVERDUE_CHECKOUT}: daysOverdue must be an int >= 1, "
            f"got {params['daysOverdue']!r}"
        )


def _check_maintenance_overdue(params):
    _check_params(MAINTENANCE_OVERDUE, params, {"scheduled"}, {"daysOverdue"})
    if not _is_iso_date(params["scheduled"]):
        raise ValueError(
            f"{MAINTENANCE_OVERDUE}: scheduled must be an ISO date string "
            f"(YYYY-MM-DD), got {params['scheduled']!r}"
        )
    if "daysOverdue" in params and not _is_positive_int(params["daysOverdue"]):
        raise ValueError(
            f"{MAINTENANCE_OVERDUE}: daysOverdue must be an int >= 1, "
            f"got {params['daysOverdue']!r}"
        )


def _check_item_expiring_soon(params):
    _check_params(ITEM_EXPIRING_SOON, params, {"days", "expires"}, set())
    if not _is_positive_int(params["days"]):
        raise ValueError(
            f"{ITEM_EXPIRING_SOON}: days must be a positive int, "
            f"got {params['days']!r}"
        )
    if not _is_iso_date(params["expires"]):
        raise ValueError(
            f"{ITEM_EXPIRING_SOON}: expires must be an ISO date string "
            f"(YYYY-MM-DD), got {params['expires']!r}"
        )


def _check_item_expired(params):
    _check_params(ITEM_EXPIRED, params, {"expires"}, {"daysExpired"})
    if not _is_iso_date(params["expires"]):
        raise ValueError(
            f"{ITEM_EXPIRED}: expires must be an ISO date string "
            f"(YYYY-MM-DD), got {params['expires']!r}"
        )
    if "daysExpired" in params and not _is_positive_int(params["daysExpired"]):
        raise ValueError(
            f"{ITEM_EXPIRED}: daysExpired must be an int >= 1, "
            f"got {params['daysExpired']!r}"
        )


_CHECKS = {
    BELOW_MINIMUM: _check_below_minimum,
    WARRANTY_EXPIRING_SOON: _check_warranty_expiring_soon,
    WARRANTY_EXPIRED: _check_warranty_expired,
    OVERDUE_CHECKOUT: _check_overdue_checkout,
    MAINTENANCE_OVERDUE: _check_maintenance_overdue,
    ITEM_EXPIRING_SOON: _check_item_expiring_soon,
    ITEM_EXPIRED: _check_item_expired,
}


def make_reason(rule, **params) -> dict:
    """Build a row reason: ``{'rule': rule, 'params': {...}}``.

    Raises ``ValueError`` on an unknown rule, a missing or unknown param, or
    params that contradict the rule's invariant.
    """
    if not isinstance(rule, str) or rule not in _CHECKS:
        raise ValueError(
            f"unknown reason rule {rule!r}; known rules: {', '.join(RULES)}"
        )
    _CHECKS[rule](params)
    return {"rule": rule, "params": params}


# --- which source emits which rules -----------------------------------------

SOURCE_RULES = {
    # services/alerts.py alert_digest() sections
    "digest.low": (BELOW_MINIMUM,),
    "digest.overdueCheckouts": (OVERDUE_CHECKOUT,),
    "digest.warrantyExpiringSoon": (WARRANTY_EXPIRING_SOON,),
    "digest.maintenanceOverdue": (MAINTENANCE_OVERDUE,),
    "digest.expiringSoon": (ITEM_EXPIRED, ITEM_EXPIRING_SOON),
    # services/restock.py restock_suggestions() rows (the GET /restock feed)
    "restock.items": (BELOW_MINIMUM,),
    # api/ha.py summary() lists
    "ha.restock.items": (BELOW_MINIMUM,),
    "ha.warrantiesExpiring.items": (WARRANTY_EXPIRING_SOON,),
    "ha.maintenance.entries": (MAINTENANCE_OVERDUE,),
    "ha.checkedOutItems": (OVERDUE_CHECKOUT,),
    "ha.expiringSoon.items": (ITEM_EXPIRED, ITEM_EXPIRING_SOON),
    # api/reports_registry.py _row() warranty status flags
    "report.warranty.expiring": (WARRANTY_EXPIRING_SOON,),
    "report.warranty.expired": (WARRANTY_EXPIRED,),
}