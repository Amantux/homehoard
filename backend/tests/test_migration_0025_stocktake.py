"""0025 adds stocktakes + stocktake_lines: downgrade -> upgrade keeps every other
row, rebuilds the same tables, rules and indexes the models declare, and a second
upgrade is a no-op."""
import os

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import inspect, text

from app.extensions import db
from app.models import Group, Item, ItemHolding, Location, Stocktake, StocktakeLine

_TABLES = ("stocktakes", "stocktake_lines")


def _cfg(url):
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    cfg.attributes["url"] = url
    return cfg


def _shape():
    """Columns, foreign-key rules and indexes, as the database has them."""
    insp = inspect(db.engine)
    present = [t for t in _TABLES if t in insp.get_table_names()]
    return {t: (sorted((c["name"], c["nullable"]) for c in insp.get_columns(t)),
                sorted((f["constrained_columns"], f["referred_table"], f["options"].get("ondelete"))
                       for f in insp.get_foreign_keys(t)),
                sorted((i["name"], i["column_names"], bool(i["unique"]),
                        "open" in str(i.get("dialect_options")))
                       for i in insp.get_indexes(t)))
            for t in present}


def _add_count():
    g = Group(name="H", currency="USD")
    db.session.add(g)
    db.session.flush()
    loc = Location(name="Garage", group_id=g.id)
    item = Item(name="Tape", group_id=g.id, asset_id=1)
    db.session.add_all([loc, item])
    db.session.flush()
    holding = ItemHolding(item_id=item.id, location_id=loc.id, quantity=4, group_id=g.id)
    stocktake = Stocktake(group_id=g.id, location_id=loc.id)
    db.session.add_all([holding, stocktake])
    db.session.flush()
    db.session.add(StocktakeLine(stocktake_id=stocktake.id, item_id=item.id,
                                 holding_id=holding.id, counted_quantity=3, recorded_quantity=4))
    db.session.commit()
    return item.id, loc.id


def _round_trip(app):
    with app.app_context():
        iid, lid = _add_count()
        built = _shape()  # as create_all made it from the models
        assert set(built) == set(_TABLES)
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        command.downgrade(cfg, "0024_reports_snooze")
        assert _shape() == {}
        command.upgrade(cfg, "head")
        assert _shape() == built
        command.upgrade(cfg, "head")  # idempotent: nothing left to do

        with db.engine.begin() as c:  # an upgrade cut short after its tables
            c.execute(text("DROP INDEX uq_stocktakes_open_location"))
            c.execute(text("UPDATE alembic_version SET version_num = '0024_reports_snooze'"))
        command.upgrade(cfg, "head")
        assert _shape() == built

        with db.engine.begin() as c:
            assert c.execute(text("SELECT name FROM items WHERE id = :i"), {"i": iid}).scalar() == "Tape"
            assert c.execute(text("SELECT count(*) FROM stocktakes")).scalar() == 0
            # The server defaults stand in for a writer that names neither column.
            c.execute(text("INSERT INTO stocktakes (id, group_id, location_id, created_at, updated_at) "
                           "SELECT 's', group_id, id, created_at, updated_at FROM locations WHERE id = :l"),
                      {"l": lid})
            c.execute(text("INSERT INTO stocktake_lines (id, stocktake_id, item_id, counted_quantity, "
                           "recorded_quantity, created_at, updated_at) SELECT 'l', 's', id, 1, 2, "
                           "created_at, updated_at FROM items WHERE id = :i"), {"i": iid})
            assert c.execute(text("SELECT status FROM stocktakes")).scalar() == "open"
            assert not c.execute(text("SELECT applied FROM stocktake_lines")).scalar()


def test_0025_round_trip_sqlite(app):
    _round_trip(app)


@pytest.mark.skipif(not os.environ.get("HH_TEST_PG_URL"),
                    reason="set HH_TEST_PG_URL to a throwaway Postgres to run")
def test_0025_round_trip_postgres(monkeypatch):
    from app import create_app
    monkeypatch.setenv("HBOX_DATABASE_URL", os.environ["HH_TEST_PG_URL"])
    _round_trip(create_app())
