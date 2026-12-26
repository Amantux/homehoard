"""The Alembic schema-init path — fresh create AND the pre-Alembic ADOPTION/stamp
branch (the code that touches every existing install's database exactly once).

This is the riskiest code in the migration switch, so it gets direct coverage:
a future edit that breaks the stamp revision id, env.py URL passing, or the
create_all→stamp→upgrade ordering must fail here, not in production.
"""
import os

import pytest
from alembic.config import Config as AlembicConfig
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from app import _run_migrations
from app.config import Config
from app.extensions import db
from app.models import Group, User


def _revision():
    with db.engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def _head():
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def test_fresh_db_is_at_head(app):
    with app.app_context():
        assert inspect(db.engine).has_table("alembic_version")
        assert _revision() == _head()


def test_pre_alembic_db_is_adopted_and_data_survives(app):
    with app.app_context():
        # Seed real data through the ORM (real constraints)…
        g = Group(name="H", currency="USD")
        db.session.add(g)
        db.session.flush()
        db.session.add(User(name="Alex", email="a@x.com", password_hash="x",
                            is_superuser=False, is_owner=True, group_id=g.id))
        db.session.commit()
        # …then simulate a PRE-Alembic install by removing the version marker.
        db.session.execute(text("DROP TABLE alembic_version"))
        db.session.commit()
        assert not inspect(db.engine).has_table("alembic_version")

        # Adoption: fill gaps → stamp baseline → upgrade to head, data intact.
        _run_migrations(app)

        assert _revision() == _head()  # reaches head (baseline + deltas)
        assert db.session.query(User).filter_by(email="a@x.com").count() == 1


def test_bare_config_resolves_the_env_database_url(monkeypatch, tmp_path):
    """`Config.sqlalchemy_uri()` called on Config itself — the branch
    migrations/env.py uses for the standalone `alembic` CLI. The subclass tests
    below exercise a different branch, so this one was uncovered.
    """
    monkeypatch.setenv("HBOX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HBOX_DATABASE_URL", "postgresql://u:p@h/db")

    assert Config.sqlalchemy_uri() == "postgresql+psycopg://u:p@h/db"


def test_bare_config_db_url_survives_an_unrelated_invalid_setting(monkeypatch, tmp_path):
    """Recovering a broken deployment with `alembic upgrade head` must not abort
    because CORS_ORIGINS or SECRET_KEY is wrong — it only asked which database."""
    monkeypatch.setenv("HBOX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HBOX_DATABASE_URL", "sqlite:///x.db")
    monkeypatch.setenv("HBOX_CORS_ORIGINS", "example.com")
    monkeypatch.setenv("HBOX_SECRET_KEY", "short")

    assert Config.sqlalchemy_uri() == "sqlite:///x.db"


def test_url_validation_and_normalization(tmp_path):
    assert Config._normalize_db_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert Config._normalize_db_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"

    class Base(Config):
        DATA_DIR = str(tmp_path)

    class Blank(Base):
        DATABASE_URL = "   "
    assert Blank.sqlalchemy_uri().startswith("sqlite")  # whitespace → SQLite default

    class Async(Base):
        DATABASE_URL = "postgresql+asyncpg://u@h/db"
    with pytest.raises(RuntimeError, match="psycopg"):
        Async.sqlalchemy_uri()

    class Mysql(Base):
        DATABASE_URL = "mysql://u@h/db"
    with pytest.raises(RuntimeError, match="unsupported"):
        Mysql.sqlalchemy_uri()


def test_dedupe_asset_ids_renumbers_duplicates():
    """The 0004 backfill gives duplicate per-group asset ids distinct values, keeping
    the oldest row's id and moving later duplicates to the group's next free id."""
    import importlib.util
    import os
    from sqlalchemy import create_engine, text

    here = os.path.dirname(os.path.dirname(__file__))
    path = os.path.join(here, "migrations", "versions", "0004_uq_items_group_asset.py")
    spec = importlib.util.spec_from_file_location("m0004", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    eng = create_engine("sqlite:///:memory:")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE items(id TEXT PRIMARY KEY, group_id TEXT, "
                       "asset_id INT, created_at TEXT)"))
        for i, (g, a) in enumerate([("g1", 1), ("g1", 2), ("g1", 2), ("g2", 5)]):
            c.execute(text("INSERT INTO items VALUES(:i,:g,:a,:t)"),
                      {"i": f"id{i}", "g": g, "a": a, "t": f"2020-01-0{i + 1}"})
        m._dedupe_asset_ids(c)
        rows = c.execute(text("SELECT group_id, asset_id FROM items")).fetchall()

    g1 = sorted(a for g, a in rows if g == "g1")
    assert g1 == [1, 2, 3]          # the two dup 2s became 2 and 3
    assert [a for g, a in rows if g == "g2"] == [5]   # other group untouched


def _cfg(url):
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    cfg.attributes["url"] = url
    return cfg


def _quantity_types(engine):
    insp = inspect(engine)
    return {f"{t}.{c['name']}": type(c["type"]).__name__
            for t in ("items", "item_holdings") for c in insp.get_columns(t)
            if c["name"] in ("quantity", "min_quantity", "target_quantity")}


def _round_trip_0019(app):
    """0019 upgrade -> downgrade -> upgrade on whatever DB `app` points at: the
    types flip both ways, quantities survive, and the SQLite table rebuild keeps
    the partial unique index's WHERE (an asset_id=0 duplicate must still insert)."""
    from alembic import command
    from app.models import Item
    with app.app_context():
        g = Group(name="H", currency="USD")
        db.session.add(g)
        db.session.flush()
        db.session.add_all([Item(name="Flour", group_id=g.id, quantity=2.5,
                                 min_quantity=1, asset_id=0),
                            Item(name="Rice", group_id=g.id, asset_id=0)])
        db.session.commit()
        gid = g.id
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        command.downgrade(cfg, "0018_maintenance_recurrence")
        assert set(_quantity_types(db.engine).values()) <= {"FLOAT", "DOUBLE_PRECISION", "REAL"}
        # A pre-migration float with 5 decimals: the upgrade must round it in
        # the STORED value, not just on ORM read (raw SQL aggregates read the
        # stored value).
        with db.engine.begin() as c:
            c.execute(text("UPDATE items SET quantity = 0.12345 WHERE name = 'Rice'"))
        command.upgrade(cfg, "head")
        assert set(_quantity_types(db.engine).values()) == {"NUMERIC"}
        assert _revision() == _head()
        with db.engine.connect() as c:
            raw = c.execute(text("SELECT quantity FROM items WHERE name = 'Rice'")).scalar()
        assert float(raw) == 0.123

        flour = db.session.query(Item).filter_by(name="Flour").one()
        assert flour.quantity == 2.5 and flour.min_quantity == 1
        db.session.add(Item(name="Salt", group_id=gid, asset_id=0))
        db.session.commit()  # partial index (asset_id > 0) still partial


def test_quantity_numeric_round_trip_sqlite(app):
    _round_trip_0019(app)


@pytest.mark.skipif(not os.environ.get("HH_TEST_PG_URL"),
                    reason="set HH_TEST_PG_URL to a throwaway Postgres to run")
def test_quantity_numeric_round_trip_postgres(monkeypatch):
    from app import create_app
    monkeypatch.setenv("HBOX_DATABASE_URL", os.environ["HH_TEST_PG_URL"])
    _round_trip_0019(create_app())


def test_expires_on_round_trip_on_a_populated_db(app):
    """0023 on a populated DB: every pre-existing row survives the add with
    expires_on NULL (nullable, no server default, no backfill), and the
    downgrade drops the column cleanly — the SQLite FK dance — so rolling the
    feature back is safe on real data."""
    from alembic import command
    from app.models import Item

    with app.app_context():
        g = Group(name="H", currency="USD")
        db.session.add(g)
        db.session.flush()
        db.session.add_all([Item(name="Flour", group_id=g.id, asset_id=0),
                            Item(name="Rice", group_id=g.id, asset_id=0)])
        db.session.commit()
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        command.downgrade(cfg, "0022_session_membership")
        assert "expires_on" not in {c["name"]
                                    for c in inspect(db.engine).get_columns("items")}
        command.upgrade(cfg, "head")

        assert _revision() == _head()
        assert "expires_on" in {c["name"]
                                for c in inspect(db.engine).get_columns("items")}
        with db.engine.connect() as c:
            rows = c.execute(text("SELECT name, expires_on FROM items "
                                  "ORDER BY name")).fetchall()
        assert [r[0] for r in rows] == ["Flour", "Rice"], "rows lost in migration"
        assert all(r[1] is None for r in rows), "existing rows must stay NULL"


def _notifier_delivery_columns(engine):
    return {c["name"] for c in inspect(engine).get_columns("notifiers")
            if c["name"] in ("last_sent_at", "last_ok", "last_error",
                             "consecutive_failures")}


def test_notifiers_delivery_state_round_trip(app):
    """0026 is expand-only: upgrade adds the four delivery-state columns,
    downgrade drops exactly them, upgrade restores them. The fresh `app` DB
    already carries the columns (the metadata-driven baseline builds them
    from the current models), so the real exercise is the drop/re-add path an
    existing install goes through — and the pre-existing notifier row must
    survive the SQLite table rebuild with all four NULL ("never sent")."""
    from alembic import command
    from app.models import Notifier, User

    new = {"last_sent_at", "last_ok", "last_error", "consecutive_failures"}

    with app.app_context():
        g = Group(name="H", currency="USD")
        db.session.add(g)
        db.session.flush()
        u = User(name="Alex", email="a@x.com", password_hash="x",
                 is_superuser=False, is_owner=True, group_id=g.id)
        db.session.add(u)
        db.session.flush()
        db.session.add(Notifier(name="hook", url="https://example.test/hook",
                                group_id=g.id, user_id=u.id))
        db.session.commit()

        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        command.upgrade(cfg, "head")
        assert new <= _notifier_delivery_columns(db.engine)

        command.downgrade(cfg, "0020_auth_lifecycle")
        assert not (_notifier_delivery_columns(db.engine) & new)
        assert _revision() == "0020_auth_lifecycle"

        command.upgrade(cfg, "head")
        assert new <= _notifier_delivery_columns(db.engine)
        assert _revision() == _head()

        with db.engine.connect() as c:
            row = c.execute(text(
                "SELECT name, last_sent_at, last_ok, last_error, "
                "consecutive_failures FROM notifiers")).one()
        assert row[0] == "hook"
        assert row[1:] == (None, None, None, None)
