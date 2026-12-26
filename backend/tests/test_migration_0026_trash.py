"""0026 adds trash_entries: downgrade -> upgrade keeps every other row, rebuilds the table,
rules and indexes the models declare, and a second upgrade is a no-op."""
import os

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import inspect, text

from app.extensions import db
from app.models import Group, Item, TrashEntry, User

_TABLE = "trash_entries"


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
        db.session.add_all([u, Item(name="Tape", group_id=g.id, asset_id=1)])
        db.session.flush()
        db.session.add(TrashEntry(kind="item", name="Old", target_id="t", payload="{}",
                                  group_id=g.id, deleted_by_id=u.id))
        db.session.commit()
        gid, uid = g.id, u.id
        built = _shape()
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        command.downgrade(cfg, "0025_stocktake")
        assert _shape() is None
        command.upgrade(cfg, "head")
        assert _shape() == built
        command.upgrade(cfg, "head")
        with db.engine.begin() as c:  # an upgrade cut short after its table
            c.execute(text("DROP INDEX ix_trash_entries_deleted_at"))
            c.execute(text("UPDATE alembic_version SET version_num = '0025_stocktake'"))
        command.upgrade(cfg, "head")
        assert _shape() == built

        with db.engine.begin() as c:
            assert c.execute(text("SELECT name FROM items")).scalar() == "Tape"
            assert c.execute(text("SELECT count(*) FROM trash_entries")).scalar() == 0
            c.execute(text("INSERT INTO trash_entries (id, kind, name, target_id, payload, deleted_at, "
                           "deleted_by_id, group_id) SELECT 'x', 'item', 'n', 't', '{}', created_at, "
                           "id, group_id FROM users WHERE id = :u"), {"u": uid})
            assert not c.execute(text("SELECT hidden FROM trash_entries")).scalar()
            c.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
            assert c.execute(text("SELECT deleted_by_id FROM trash_entries")).all() == [(None,)]
            c.execute(text("DELETE FROM items"))
            c.execute(text("DELETE FROM groups WHERE id = :g"), {"g": gid})
            assert c.execute(text("SELECT count(*) FROM trash_entries")).scalar() == 0


def test_0026_round_trip_sqlite(app):
    _round_trip(app)


@pytest.mark.skipif(not os.environ.get("HH_TEST_PG_URL"),
                    reason="set HH_TEST_PG_URL to a throwaway Postgres to run")
def test_0026_round_trip_postgres(monkeypatch):
    from app import create_app
    monkeypatch.setenv("HBOX_DATABASE_URL", os.environ["HH_TEST_PG_URL"])
    _round_trip(create_app())
