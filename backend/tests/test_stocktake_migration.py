"""0021's round-trip smoke test: the guarded create/drop survive a
downgrade -> upgrade cycle (the harness's 0019 round-trip already drives 0021
both ways; this pins the stocktake tables themselves), the one-open-session
partial unique index comes back, and repeating either direction is a clean
no-op — the guards, not alembic's bookkeeping, are what make that true. The
fresh-DB path (create_all builds the tables, then the guarded upgrade is a
no-op) is covered by test_fresh_db_is_at_head in test_migrations.py."""
import os

from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from app.extensions import db

TABLES = {"stocktake_session", "stocktake_entry"}


def _revision():
    with db.engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def _head():
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def _cfg(url):
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    cfg.attributes["url"] = url
    return cfg


def _present():
    insp = inspect(db.engine)
    return {t for t in TABLES if insp.has_table(t)}


def test_0021_stocktake_round_trip(app):
    with app.app_context():
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        assert _present() == TABLES  # the app fixture's DB is at head
        command.downgrade(cfg, "0020_auth_lifecycle")
        assert _present() == set()

        # The guard, not alembic's bookkeeping, is what makes the drop safe to
        # repeat: stamp back to 0021 with the tables gone and downgrade again.
        with db.engine.begin() as c:
            c.execute(text("UPDATE alembic_version "
                           "SET version_num = '0021_stocktake'"))
        command.downgrade(cfg, "0020_auth_lifecycle")  # tables already gone
        command.upgrade(cfg, "head")                   # recreate from nothing
        assert _present() == TABLES
        assert _revision() == _head()

        # The one-open-session index survived the round-trip. (SQLite reflects
        # `unique` as 1, Postgres as True — bool() is the common ground.)
        idx = {i["name"]: i for i in inspect(db.engine).get_indexes("stocktake_session")}
        assert bool(idx["uq_stocktake_open_per_group"]["unique"]) is True
        entry_idx = {i["name"] for i in inspect(db.engine).get_indexes("stocktake_entry")}
        assert "uq_stocktake_entry_session_item" in entry_idx

        command.upgrade(cfg, "head")  # already at head: a no-op, still clean
        assert _revision() == _head()
        assert _present() == TABLES