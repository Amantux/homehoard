"""Field-level validation errors for the JSON API.

``abort_fields({"name": "Name is required"})`` produces a 422 whose body is
``{"error": <message>, "requestId": ..., "fields": {...}}`` (the ``unhandled``
handler in ``app/__init__.py`` adds ``fields``), so the SPA can render each
message under its input instead of a single toast.
"""
import unicodedata
from datetime import date, datetime, timedelta
from typing import NoReturn

from flask import request
from werkzeug.exceptions import BadRequest, UnprocessableEntity, UnsupportedMediaType


class FieldValidationError(UnprocessableEntity):
    """422 carrying a ``fields`` mapping of field name -> curated message."""

    def __init__(self, fields: dict[str, str], message: str) -> None:
        super().__init__(description=message)
        self.fields = fields


def abort_fields(fields: dict[str, str], message: str = "validation failed") -> NoReturn:
    raise FieldValidationError(fields, message)


def json_body() -> dict:
    """The request's JSON body as a dict, or a 422. ``get_json(force=True)``
    hands back whatever parsed — a list, a string, a number — and the handler's
    ``data.get(...)`` then 500s; a non-object body is a client error."""
    if not request.get_data():
        return {}  # empty body: same as the old ``... or {}``
    # A body sent with no credential must say it is JSON. text/plain (and the form
    # types) need no CORS preflight, so with auth off any web page could otherwise
    # post one and have it run as the household owner. A caller presenting an
    # Authorization header proves itself with that instead, so machine clients
    # that omit the content type keep working (hence force=True below).
    if not request.is_json and not request.headers.get("Authorization", "").strip():
        raise UnsupportedMediaType(
            description="Send the request body as JSON (Content-Type: application/json)")
    try:
        data = request.get_json(force=True)
    except BadRequest:
        # Did not parse: say so, rather than claiming the shape was wrong.
        # (silent=True would return None here, indistinguishable from ``null``.)
        abort_fields({"body": "is not valid JSON"}, "Request body is not valid JSON")
    if not isinstance(data, dict):
        abort_fields({"body": "must be a JSON object"}, "Request body must be a JSON object")
    return data


# Emails the server mints for its own synthetic users: the shared local user
# (auth.DEFAULT_EMAIL) and HA-ingress users (``ha:<id>``). Registering or
# switching to one would collide with — or impersonate — those accounts.
_RESERVED_EMAIL_DOMAIN = "@easyinventory"
_RESERVED_EMAIL_PREFIX = "ha:"


def clean_email(value: object, field: str = "email") -> str:
    """Normalised (stripped, lower-cased) email, or a 422 on ``field``."""
    if not isinstance(value, str) or not value.strip():
        abort_fields({field: "Email is required"}, "Email is required")
    # NFKC first and drop format characters (zero-width joiners and friends,
    # category Cf): "\u200bha:1@x" would otherwise render as a reserved address
    # in the members list while slipping past the prefix/suffix checks.
    email = unicodedata.normalize("NFKC", value)
    email = "".join(c for c in email if unicodedata.category(c) != "Cf").strip().lower()
    if email.startswith(_RESERVED_EMAIL_PREFIX) or email.endswith(_RESERVED_EMAIL_DOMAIN):
        abort_fields({field: "This email address is reserved"}, "This email address is reserved")
    local, at, domain = email.partition("@")
    if not at or not local or not domain or "@" in domain or any(c.isspace() for c in email):
        abort_fields({field: "Enter a valid email address"}, "Enter a valid email address")
    return email


def clean_name(value: object, field: str = "name") -> str:
    """A non-empty name string (stripped), or a 422 on ``field``."""
    if not isinstance(value, str) or not value.strip():
        abort_fields({field: "Name is required"}, "Name is required")
    return value.strip()


LIST_LIMIT_MAX = 1000


def list_limit() -> int | None:
    """Optional ``?limit=`` for a bare-array list route: None (unbounded, the
    original contract) unless the caller asks, then clamped to 1..1000 and a
    non-integer is ignored — the same rules as items' ``pageSize`` so one API
    has one way of reading a cap. A default cap was tried and rejected: a
    silently truncated locations list orphans children in the tree view.
    """
    raw = request.args.get("limit")
    if raw is None or raw == "":
        return None
    try:
        n = int(raw)
    except ValueError:
        return None
    return min(max(1, n), LIST_LIMIT_MAX)


# The furthest a snooze reaches: one call must never silence an alert for good
# (9999-12-31 would). A longer quiet is a re-snooze when it comes back.
SNOOZE_MAX_DAYS = 365


def snooze_until(data: dict, group) -> datetime:
    """The ``until`` of a snooze body: an ISO calendar day (``YYYY-MM-DD``), the
    household-local day the attention row comes back on. Returned as UTC
    midnight, how every calendar date is stored. 422 (on ``until``) unless it is
    a real day strictly after the household's today — a snooze that is already
    over would be a write that changes nothing the user can see — and at most
    ``SNOOZE_MAX_DAYS`` after it."""
    from ..services.report_dates import today_local  # local: api -> services only here

    raw = data.get("until")
    try:
        day = date.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        day = None
    if day is None:
        abort_fields({"until": "Select the day when this comes back (YYYY-MM-DD)."},
                     "until must be a calendar date (YYYY-MM-DD)")
    today = today_local(group)
    if day <= today:
        abort_fields({"until": "Select a day after today."},
                     "until must be after today")
    if day > today + timedelta(days=SNOOZE_MAX_DAYS):
        abort_fields({"until": "Select a day within a year. You can snooze it again when it comes back."},
                     "until must be within a year")
    return datetime(day.year, day.month, day.day)
