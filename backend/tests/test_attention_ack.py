"""attention_acks — snooze / acknowledge an alert for one (group, kind, item).

One ack per (group, kind, item): a pure ack (until_date NULL) closes the alert,
a snooze sets until_date into the future. The UNIQUE constraint makes a re-ack
an upsert (update the same row), never a second ack.
"""
from datetime import date, datetime

import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import AttentionAck, Group, Item


def _seed(app) -> tuple[str, str]:
    """A group + item to ack against, as (group_id, item_id)."""
    with app.app_context():
        group = Group(name="H", currency="USD")
        db.session.add(group)
        db.session.flush()
        item = Item(name="Drill", group_id=group.id, asset_id=0)
        db.session.add(item)
        db.session.commit()
        return group.id, item.id


def _ack(group_id, item_id, kind, *, reason=None, until_date=None, acked_at=None):
    return AttentionAck(
        group_id=group_id, kind=kind, item_id=item_id, reason=reason,
        acked_at=acked_at or datetime(2026, 11, 27, 9, 0, 0), until_date=until_date,
    )


def _one(app, group_id, kind, item_id) -> AttentionAck:
    return (
        db.session.query(AttentionAck)
        .filter_by(group_id=group_id, kind=kind, item_id=item_id)
        .one()
    )


def test_attention_ack_round_trips_and_snoozes(app):
    group_id, item_id = _seed(app)
    with app.app_context():
        db.session.add(_ack(group_id, item_id, "checkout", reason="borrowed for the deck"))
        db.session.commit()

        ack = _one(app, group_id, "checkout", item_id)
        assert ack.item_id == item_id
        assert ack.kind == "checkout"
        assert ack.reason == "borrowed for the deck"
        assert ack.acked_at == datetime(2026, 11, 27, 9, 0, 0)
        assert ack.until_date is None  # pure ack -> closed

        # Snooze: until_date into the future defers the ack; clearing it back to
        # a pure ack is the same row's lifecycle.
        ack.until_date = date(2026, 12, 15)
        db.session.commit()
        assert _one(app, group_id, "checkout", item_id).until_date == date(2026, 12, 15)


def test_attention_ack_unique_per_group_kind_item(app):
    group_id, item_id = _seed(app)
    with app.app_context():
        db.session.add(_ack(group_id, item_id, "warranty", reason="warrantee let it lapse"))
        db.session.commit()

        # Duplicate (group, kind, item) is rejected by the unique constraint...
        db.session.add(_ack(group_id, item_id, "warranty", reason="again"))
        with pytest.raises(IntegrityError):
            db.session.flush()
        db.session.rollback()

        assert (db.session.query(AttentionAck)
                .filter_by(group_id=group_id, kind="warranty", item_id=item_id)
                .count()) == 1

        # ...and the chosen policy for a re-ack is an upsert: update the SAME row.
        ack = _one(app, group_id, "warranty", item_id)
        ack.reason = "re-acked after snooze"
        ack.until_date = date(2027, 1, 1)
        db.session.commit()
        assert (db.session.query(AttentionAck)
                .filter_by(group_id=group_id, kind="warranty", item_id=item_id)
                .count()) == 1
        assert _one(app, group_id, "warranty", item_id).until_date == date(2027, 1, 1)
