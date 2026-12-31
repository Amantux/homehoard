"""0028 adds shopping_list_items: downgrade -> upgrade rebuilds the table with
the columns and FKs the models declare, a second upgrade is a no-op, and the
queue's "once" rule (group_id, item_id unique) and cascade semantics hold on
the rebuilt table."""
import os

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import Group, Item, ShoppingListItem, User

_TABLE = "shopping_list_items"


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
            sorted((f["constrained_columns"], f["referred_table"],
                    f["options"].get("ondelete"))
                   for f in insp.get_foreign_keys(_TABLE)))


def _round_trip(app):
    with app.app_context():
        g = Group(name="H", currency="USD")
        db.session.add(g)
        db.session.flush()
        u = User(name="A", email="a@b.c", password_hash="x", group_id=g.id)
        rice = Item(name="Rice", group_id=g.id, asset_id=1)
        tape = Item(name="Tape", group_id=g.id, asset_id=2)
        db.session.add_all([u, rice, tape])
        db.session.flush()
        db.session.add_all([
            ShoppingListItem(group_id=g.id, item_id=rice.id, added_by_id=u.id,
                             note="the 40-pack"),
            ShoppingListItem(group_id=g.id, item_id=tape.id, added_by_id=u.id),
        ])
        db.session.commit()
        gid, uid, rice_id, tape_id = g.id, u.id, rice.id, tape.id
        built = _shape()
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        command.downgrade(cfg, "0027_password_reset")
        assert _shape() is None
        command.upgrade(cfg, "head")
        assert _shape() == built
        command.upgrade(cfg, "head")  # idempotent: nothing left to do

        with db.engine.begin() as c:  # the rest of the database survived the drop
            assert sorted(r.name for r in c.execute(text("SELECT name FROM items"))) \
                == ["Rice", "Tape"]
            # The queue rows themselves did not: the table was dropped and
            # rebuilt empty, which is what a drop-and-recreate means.
            assert c.execute(text(f"SELECT count(*) FROM {_TABLE}")).scalar() == 0
            c.execute(text(f"INSERT INTO {_TABLE} (id, group_id, item_id, added_by_id, "
                           "added_at, note) VALUES ('q1', :g, :r, :u, "
                           "'2026-06-01 10:00:00', 'the 40-pack')"),
                      {"g": gid, "r": rice_id, "u": uid})
            c.execute(text(f"INSERT INTO {_TABLE} (id, group_id, item_id, added_at) "
                           "VALUES ('q2', :g, :t, '2026-06-02 10:00:00')"),
                      {"g": gid, "t": tape_id})
        # The "once" rule: (group_id, item_id) is unique — the queue's
        # idempotency is a database constraint, not a check-then-insert.
        with pytest.raises(IntegrityError):
            with db.engine.begin() as c:
                c.execute(text(f"INSERT INTO {_TABLE} (id, group_id, item_id, added_at) "
                                "VALUES ('q3', :g, :r, '2026-06-03 10:00:00')"),
                          {"g": gid, "r": rice_id})
        with db.engine.begin() as c:
            # The account dies; "someone queued this" outlives the person.
            c.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
            assert c.execute(text(f"SELECT added_by_id FROM {_TABLE} "
                                  "ORDER BY id")).all() == [(None,), (None,)]
            # The item dies, and its queue entry with it.
            c.execute(text("DELETE FROM items WHERE id = :r"), {"r": rice_id})
            assert c.execute(text(f"SELECT id FROM {_TABLE}")).all() == [("q2",)]
            # The household goes last. Items reference the group without a
            # cascade, so they go first — the queue's last row with its item —
            # and then the group drops clean with nothing left to reference it.
            c.execute(text("DELETE FROM items"))
            c.execute(text("DELETE FROM groups WHERE id = :g"), {"g": gid})
            assert c.execute(text(f"SELECT count(*) FROM {_TABLE}")).scalar() == 0


def test_0028_round_trip_sqlite(app):
    _round_trip(app)


@pytest.mark.skipif(not os.environ.get("HH_TEST_PG_URL"),
                    reason="set HH_TEST_PG_URL to a throwaway Postgres to run")
def test_0028_round_trip_postgres(monkeypatch):
    from app import create_app
    monkeypatch.setenv("HBOX_DATABASE_URL", os.environ["HH_TEST_PG_URL"])
    _round_trip(create_app())