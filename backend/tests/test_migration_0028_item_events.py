"""0028 adds item_events: downgrade -> upgrade keeps every other row, rebuilds the table
and index the model declares, and a second upgrade is a no-op."""
import os

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import inspect, text

from app.extensions import db
from app.models import Group, Item, ItemEvent, User

_TABLE = "item_events"


def _cfg(url):
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    cfg.attributes["url"] = url
    return cfg


def _shape():
    insp = inspect(db.engine)
    if _TABLE not in insp.get_table_names():
        return None
    return (sorted((c["name"], c["nullable"]) for c in insp.get_columns(_TABLE)),
            sorted((f["constrained_columns"], f["referred_table"], f["options"].get("ondelete"))
                   for f in insp.get_foreign_keys(_TABLE)),
            sorted((i["name"], i["column_names"]) for i in insp.get_indexes(_TABLE)))


def _round_trip(app):
    with app.app_context():
        g = Group(name="H", currency="USD")
        db.session.add(g)
        db.session.flush()
        u = User(name="A", email="a@b.c", password_hash="x", group_id=g.id)
        item = Item(name="Tape", group_id=g.id, asset_id=1)
        db.session.add_all([u, item])
        db.session.flush()
        db.session.add(ItemEvent(item_id=item.id, actor="A", kind="edit", field="name",
                                 old_value="Old", new_value="Tape"))
        db.session.commit()
        gid, iid = g.id, item.id
        built = _shape()
        db.session.remove()
        db.engine.dispose()

        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        command.downgrade(cfg, "0027_password_reset")
        assert _shape() is None
        command.upgrade(cfg, "head")
        assert _shape() == built
        command.upgrade(cfg, "head")
        with db.engine.begin() as c:  # an upgrade cut short after its table
            c.execute(text("DROP INDEX ix_item_events_item_created"))
            c.execute(text("UPDATE alembic_version SET version_num = '0027_password_reset'"))
        command.upgrade(cfg, "head")
        assert _shape() == built

        with db.engine.begin() as c:
            assert c.execute(text("SELECT name FROM items")).scalar() == "Tape"
            assert c.execute(text("SELECT count(*) FROM item_events")).scalar() == 0
            # A writer that names only the required columns gets nulls for the rest.
            c.execute(text("INSERT INTO item_events (id, item_id, actor, kind, created_at) "
                           "SELECT 'e', id, 'A', 'edit', created_at FROM items"))
            assert c.execute(text("SELECT field, old_value, new_value FROM item_events")).all() == [
                (None, None, None)]
            c.execute(text("DELETE FROM item_events WHERE item_id = :i"), {"i": iid})
            c.execute(text("DELETE FROM users"))
            c.execute(text("DELETE FROM items"))
            c.execute(text("DELETE FROM groups WHERE id = :g"), {"g": gid})


def test_0028_round_trip_sqlite(app):
    _round_trip(app)


@pytest.mark.skipif(not os.environ.get("HH_TEST_PG_URL"),
                    reason="set HH_TEST_PG_URL to a throwaway Postgres to run")
def test_0028_round_trip_postgres(monkeypatch):
    from app import create_app
    monkeypatch.setenv("HBOX_DATABASE_URL", os.environ["HH_TEST_PG_URL"])
    _round_trip(create_app())