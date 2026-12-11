"""The versioned ReportRow contract.

One module owns the row shape that every report and digest builds and consumes, so
a stale or malformed row fails loudly (:class:`ReportRowError`) instead of being
silently accepted and mis-rendered later.

Schema version 1 - the current shape:

    {"schema_version": 1, "kind": <str>, "label": <str>, "value": <number>}

``kind`` names the row type (``item`` for a valuation line; an alert kind for a
digest entry), ``label`` is the human-readable name, and ``value`` is the worth
the household gets out of the row. Additive fields arrive with a bumped
``SCHEMA_VERSION`` and a migration; an unrecognised key is never guessed at.
"""
from __future__ import annotations

SCHEMA_VERSION = 1

_REQUIRED = ("schema_version", "kind", "label", "value")
_KNOWN = frozenset(_REQUIRED)


class ReportRowError(ValueError):
    """A payload is not a valid ReportRow of the current schema version."""


class ReportRow:
    """One row of a report or digest, already validated against the schema."""

    __slots__ = ("kind", "label", "value")

    def __init__(self, kind: str, label: str, value: float) -> None:
        self.kind = kind
        self.label = label
        self.value = value

    @classmethod
    def from_dict(cls, d: object) -> "ReportRow":
        """Validate a row payload against :data:`SCHEMA_VERSION`.

        Loud by design - no silent coercion, no defaulting. Raises
        :class:`ReportRowError` on a non-dict payload, an unknown or non-integer
        ``schema_version``, missing required fields, unknown fields, or wrong
        field types.
        """
        if not isinstance(d, dict):
            raise ReportRowError("ReportRow must be a JSON object")
        missing = [f for f in _REQUIRED if f not in d]
        if missing:
            raise ReportRowError(
                f"ReportRow is missing required field(s): {', '.join(missing)}")
        version = d["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int):
            raise ReportRowError(
                f"ReportRow field 'schema_version' must be an integer, "
                f"got {type(version).__name__}")
        if version != SCHEMA_VERSION:
            raise ReportRowError(
                f"unknown ReportRow schema_version {version!r}; "
                f"this module implements schema version {SCHEMA_VERSION}")
        unknown = sorted(set(d) - _KNOWN)
        if unknown:
            raise ReportRowError(
                f"unknown ReportRow field(s) for schema version "
                f"{SCHEMA_VERSION}: {', '.join(unknown)}")
        kind = d["kind"]
        if not isinstance(kind, str) or not kind.strip():
            raise ReportRowError("ReportRow field 'kind' must be a non-empty string")
        label = d["label"]
        if not isinstance(label, str) or not label.strip():
            raise ReportRowError(
                "ReportRow field 'label' must be a non-empty string")
        value = d["value"]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ReportRowError("ReportRow field 'value' must be a number")
        return cls(kind=kind, label=label, value=value)

    def to_dict(self) -> dict:
        """The canonical wire form of this row: its schema_version plus fields."""
        return {
            "schema_version": SCHEMA_VERSION,
            "kind": self.kind,
            "label": self.label,
            "value": self.value,
        }
