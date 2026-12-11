"""The versioned ReportRow contract: loud validation, no silent coercion."""
import pytest

from app.services.report_row import ReportRow, ReportRowError, SCHEMA_VERSION


def _row(**over):
    d = {"schema_version": SCHEMA_VERSION, "kind": "item",
         "label": "Drill", "value": 100.0}
    d.update(over)
    return d


def test_schema_version_is_the_current_one():
    assert SCHEMA_VERSION == 1


def test_valid_row_round_trips_through_to_dict():
    d = {"schema_version": 1, "kind": "item", "label": "Drill", "value": 100.0}
    row = ReportRow.from_dict(d)
    assert isinstance(row, ReportRow)
    assert row.kind == "item"
    assert row.label == "Drill"
    assert row.value == 100.0
    assert row.to_dict() == d


def test_valid_row_accepts_an_integer_value():
    row = ReportRow.from_dict(
        {"schema_version": 1, "kind": "item", "label": "Ladder", "value": 50})
    assert row.to_dict() == {"schema_version": 1, "kind": "item",
                             "label": "Ladder", "value": 50}


def test_unknown_schema_version_raises():
    with pytest.raises(ReportRowError):
        ReportRow.from_dict(
            {"schema_version": 2, "kind": "item", "label": "Drill", "value": 1.0})


def test_non_integer_schema_version_raises():
    with pytest.raises(ReportRowError):
        ReportRow.from_dict(
            {"schema_version": "1", "kind": "item", "label": "Drill", "value": 1.0})


def test_missing_required_field_raises():
    with pytest.raises(ReportRowError):
        ReportRow.from_dict(
            {"schema_version": 1, "kind": "item", "value": 1.0})  # no label
    with pytest.raises(ReportRowError):
        ReportRow.from_dict(
            {"schema_version": 1, "label": "Drill", "value": 1.0})  # no kind


def test_unknown_extra_field_raises():
    with pytest.raises(ReportRowError):
        ReportRow.from_dict(
            _row(extra=1))  # unknown key is not silently dropped


def test_wrong_field_type_raises():
    with pytest.raises(ReportRowError):
        ReportRow.from_dict(
            _row(kind=7))  # kind must be a string, not an int
    with pytest.raises(ReportRowError):
        ReportRow.from_dict(_row(value="100"))  # value must be a number


def test_non_dict_payload_raises():
    with pytest.raises(ReportRowError):
        ReportRow.from_dict(["schema_version", 1])  # a list is not a row
