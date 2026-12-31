"""0024 adds items.snoozed_until + items.checkout_snoozed_until +
maintenance_entries.snoozed_until: upgrade ->
downgrade -> upgrade keeps every row, pre-0024 rows read as not snoozed, and a
second upgrade is a no-op."""
import os

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import inspect, text

from app.extensions import db
from app.models import Group, Item, MaintenanceEntry

_TABLES = ("items", "maintenance_entries")


def _cfg(url):
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    cfg.attributes["url"] = url
    return cfg


_COLS = {("items", "snoozed_until"), ("items", "checkout_snoozed_until"),
         ("maintenance_entries", "snoozed_until")}


def _snooze_cols():
    insp = inspect(db.engine)
    return {(t, c["name"]) for t in _TABLES for c in insp.get_columns(t)} & _COLS


def _round_trip(app):
    with app.app_context():
        g = Group(name="H", currency="USD")
        db.session.add(g)
        db.session.flush()
        item = Item(name="Furnace", group_id=g.id, asset_id=1)
        db.session.add(item)
        db.session.flush()
        db.session.add(MaintenanceEntry(name="Filter", item_id=item.id))
        db.session.commit()
        iid = item.id
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        command.downgrade(cfg, "0023_features_item_expires_on")
        assert _snooze_cols() == set()
        command.upgrade(cfg, "head")
        assert _snooze_cols() == _COLS
        command.upgrade(cfg, "head")  # idempotent: nothing left to do

        with db.engine.connect() as c:
            row = c.execute(text("SELECT name, snoozed_until, checkout_snoozed_until "
                                 "FROM items WHERE id = :i"),
                            {"i": iid}).one()
            m = c.execute(text("SELECT name, snoozed_until FROM maintenance_entries "
                               "WHERE item_id = :i"), {"i": iid}).one()
        assert row.name == "Furnace" and row.snoozed_until is None
        assert row.checkout_snoozed_until is None
        assert m.name == "Filter" and m.snoozed_until is None


def test_0024_round_trip_sqlite(app):
    _round_trip(app)


@pytest.mark.skipif(not os.environ.get("HH_TEST_PG_URL"),
                    reason="set HH_TEST_PG_URL to a throwaway Postgres to run")
def test_0024_round_trip_postgres(monkeypatch):
    from app import create_app
    monkeypatch.setenv("HBOX_DATABASE_URL", os.environ["HH_TEST_PG_URL"])
    _round_trip(create_app())
