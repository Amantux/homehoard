"""Whole-database copy (SQLite -> Postgres migration).

The cross-engine copy is exercised SQLite -> SQLite (a live Postgres server isn't
available in this suite); the Postgres-specific type handling rides on the typed
metadata + the all-tables Postgres-DDL compile check elsewhere.
"""
import pytest
from sqlalchemy import create_engine, func, select, text

from app import _maybe_boot_migrate
from app.auth import create_token
from app.extensions import db
from app.models import Group, Item, Location, User
from app.services.db_copy import (DbCopyError, TargetNotEmpty, _order_for_self_fk,
                                  copy_database, migrate_sqlite_to_postgres)


def _seed(app):
    with app.app_context():
        g = Group(name="H", currency="usd")
        db.session.add(g)
        db.session.flush()
        db.session.add(User(name="Alex", email="a@x.com", password_hash="x",
                            is_superuser=False, is_owner=True, group_id=g.id))
        db.session.add(Item(name="Drill", group_id=g.id))
        db.session.commit()
        return db.session.query(User).filter_by(email="a@x.com").first().id


def test_copy_preserves_all_tables_ids_and_counts(app, tmp_path):
    user_id = _seed(app)
    target = f"sqlite:///{tmp_path}/target.db"

    report = copy_database(app.config["SQLALCHEMY_DATABASE_URI"], target)

    assert report["ok"] and report["tables"]["users"] == 1
    assert set(report["tables"]) == {t.name for t in db.metadata.sorted_tables}
    eng = create_engine(target)
    with eng.connect() as c:
        assert c.execute(select(func.count()).select_from(User.__table__)).scalar() == 1
        row = c.execute(select(User.__table__.c.id, User.__table__.c.email)).first()
    assert row[0] == user_id and row[1] == "a@x.com"  # id + data preserved
    eng.dispose()


def test_order_for_self_fk_puts_parents_first():
    rows = [{"id": "c", "parent_id": "p", "name": "child"},
            {"id": "p", "parent_id": None, "name": "parent"}]
    ids = [r["id"] for r in _order_for_self_fk(Location.__table__, rows)]
    assert ids.index("p") < ids.index("c")


def test_copy_preserves_nested_locations(app, tmp_path):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    # Enforce FKs per-row on every connection (Postgres semantics), so this fails
    # if the self-FK parent-before-child ordering isn't applied in the copy loop.
    def _fk(dbapi, _):
        try:
            dbapi.execute("PRAGMA foreign_keys=ON")
        except Exception:  # noqa: BLE001
            pass
    event.listen(Engine, "connect", _fk)
    try:
        with app.app_context():
            g = Group(name="H", currency="usd")
            db.session.add(g)
            db.session.flush()
            # Build child FIRST (lower rowid, null parent), then the parent, then
            # link — so the natural read order is child-before-parent. Without the
            # reordering the FK-enforced insert would fail; this is the real guard.
            child = Location(name="Shelf", group_id=g.id)
            db.session.add(child)
            db.session.flush()
            parent = Location(name="Garage", group_id=g.id)
            db.session.add(parent)
            db.session.flush()
            child.parent_id = parent.id
            db.session.commit()
            parent_id = parent.id
        target = f"sqlite:///{tmp_path}/nested.db"

        report = copy_database(app.config["SQLALCHEMY_DATABASE_URI"], target)

        assert report["tables"]["locations"] == 2
        eng = create_engine(target)
        with eng.connect() as c:
            links = dict(c.execute(select(Location.__table__.c.name,
                                          Location.__table__.c.parent_id)).all())
        assert links["Shelf"] == parent_id  # child still points at its parent
        eng.dispose()
    finally:
        event.remove(Engine, "connect", _fk)


def test_endpoint_forbidden_for_non_owner(app):
    with app.app_context():
        g = Group(name="H", currency="usd")
        db.session.add(g)
        db.session.flush()
        member = User(name="Mem", email="m@x.com", password_hash="x",
                      is_superuser=False, is_owner=False, group_id=g.id)
        db.session.add(member)
        db.session.commit()
        token = create_token(member)
    r = app.test_client().post(
        "/api/v1/migrate/postgres", json={"targetUrl": "postgresql://u@h/db"},
        headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403


def test_copy_refuses_non_empty_target(app, tmp_path):
    _seed(app)
    target = f"sqlite:///{tmp_path}/t.db"
    copy_database(app.config["SQLALCHEMY_DATABASE_URI"], target)

    with pytest.raises(TargetNotEmpty):
        copy_database(app.config["SQLALCHEMY_DATABASE_URI"], target)


def test_migrate_policy_rejects_bad_endpoints(app):
    with pytest.raises(DbCopyError, match="SQLite"):
        migrate_sqlite_to_postgres("postgresql+psycopg://u@h/db", "postgresql://u@h/db2")
    with pytest.raises(DbCopyError, match="postgresql"):
        migrate_sqlite_to_postgres("sqlite:///x.db", "mysql://u@h/db")


def test_endpoint_requires_target(auth_client):
    r = auth_client.post("/api/v1/migrate/postgres", json={})
    assert r.status_code == 400


def test_endpoint_rejects_non_postgres_target(auth_client):
    r = auth_client.post("/api/v1/migrate/postgres", json={"targetUrl": "sqlite:///x.db"})
    assert r.status_code == 400
    assert "postgresql" in r.get_json()["error"]


def test_endpoint_requires_auth(client):
    assert client.post("/api/v1/migrate/postgres", json={"targetUrl": "x"}).status_code == 401


def test_boot_migrate_noops_when_disabled(app):
    with app.app_context():
        app.config["MIGRATE_FROM_SQLITE"] = False
        _maybe_boot_migrate(app)


def test_boot_migrate_skips_without_source_file(app, tmp_path):
    with app.app_context():
        app.config["MIGRATE_FROM_SQLITE"] = True
        app.config["SQLALCHEMY_DATABASE_URI"] = "postgresql+psycopg://u:p@127.0.0.1:5432/none"
        app.config["DATA_DIR"] = str(tmp_path)  # no homehoard.db here → skip before connecting
        _maybe_boot_migrate(app)


def test_boot_migrate_raises_on_failure(app, tmp_path, monkeypatch):
    # A failed boot migrate must ABORT startup, not let the app adopt+serve the
    # empty target with data stranded in SQLite.
    import app.services.db_copy as dbc
    (tmp_path / "homehoard.db").write_bytes(b"x")  # source present

    def boom(*a, **k):
        raise RuntimeError("copy failed")
    monkeypatch.setattr(dbc, "copy_database", boom)
    with app.app_context():
        app.config["MIGRATE_FROM_SQLITE"] = True
        app.config["SQLALCHEMY_DATABASE_URI"] = "postgresql+psycopg://u:p@127.0.0.1:5432/none"
        app.config["DATA_DIR"] = str(tmp_path)
        with pytest.raises(RuntimeError, match="did not start"):
            _maybe_boot_migrate(app)


def test_boot_migrate_reads_a_data_dir_with_a_percent_sequence(app, tmp_path, monkeypatch):
    # SQLAlchemy 2.1 percent-decodes the URL's database part. Unescaped, this would
    # read a different (empty) file and strand the real data in SQLite.
    from sqlalchemy.engine import make_url

    import app.services.db_copy as dbc
    data_dir = tmp_path / "a%20b"
    data_dir.mkdir()
    (data_dir / "homehoard.db").write_bytes(b"x")
    seen = []
    monkeypatch.setattr(dbc, "copy_database",
                        lambda source, target: seen.append(source) or {"total": 0})
    with app.app_context():
        app.config["MIGRATE_FROM_SQLITE"] = True
        app.config["SQLALCHEMY_DATABASE_URI"] = "postgresql+psycopg://u:p@127.0.0.1:5432/none"
        app.config["DATA_DIR"] = str(data_dir)
        _maybe_boot_migrate(app)

    assert make_url(seen[0]).database == str(data_dir / "homehoard.db")


def test_coerce_non_null_fills_added_columns(app):
    """A column added by a later migration is NULL on old source rows; the copy must
    fill it (not insert NULL) so a NOT NULL target column doesn't reject the row."""
    from app.services.db_copy import _coerce_non_null

    with app.app_context():
        items = db.metadata.tables["items"]
        rows = [{"id": "x", "name": "Drill", "group_id": "g",
                 "barcode": None, "search_text": None}]
        _coerce_non_null(items, rows)

    assert rows[0]["barcode"] == ""       # scalar default "" applied, not NULL
    assert rows[0]["search_text"] == ""


def test_dedupe_item_asset_ids_renumbers_in_memory():
    """The copy must renumber legacy duplicate asset_ids before inserting into a
    target that now carries the partial unique index (else the whole copy fails)."""
    from app.services.db_copy import _dedupe_item_asset_ids

    rows = [{"group_id": "g", "asset_id": 1}, {"group_id": "g", "asset_id": 2},
            {"group_id": "g", "asset_id": 2}, {"group_id": "g2", "asset_id": 2},
            {"group_id": "g", "asset_id": 0}]
    _dedupe_item_asset_ids(rows)

    g = sorted(r["asset_id"] for r in rows if r["group_id"] == "g" and r["asset_id"] > 0)
    assert g == [1, 2, 3]                                   # the dup 2 moved to 3
    assert [r["asset_id"] for r in rows if r["group_id"] == "g2"] == [2]   # other group kept
    assert any(r["asset_id"] == 0 for r in rows)            # 0 sentinel untouched


def test_copy_handles_legacy_duplicate_asset_ids(app, tmp_path):
    """End-to-end: a legacy source with duplicate asset_ids must copy successfully
    (the target carries the partial unique index) — the blocker fix de-dups in flight."""
    with app.app_context():
        g = Group(name="H", currency="usd")
        db.session.add(g)
        db.session.flush()
        db.session.add(User(name="A", email="a@x.com", password_hash="x",
                            is_superuser=False, is_owner=True, group_id=g.id))
        db.session.add_all([Item(name="A", group_id=g.id, asset_id=1),
                            Item(name="B", group_id=g.id, asset_id=2)])
        db.session.commit()
        # Simulate a pre-0004 DB: drop the guard, then force a duplicate asset_id.
        db.session.execute(text("DROP INDEX IF EXISTS uq_items_group_asset"))
        db.session.execute(text("UPDATE items SET asset_id = 1"))
        db.session.commit()

    target = f"sqlite:///{tmp_path}/target.db"
    report = copy_database(app.config["SQLALCHEMY_DATABASE_URI"], target)  # must not raise

    assert report["ok"]
    eng = create_engine(target)
    with eng.connect() as c:
        aids = sorted(r[0] for r in c.execute(text("SELECT asset_id FROM items")))
    assert aids == [1, 2]  # the duplicate was renumbered to a distinct id
    eng.dispose()


# --- HH-17: curated errors, rebuilt target URL ------------------------------
def test_rebuild_target_url_drops_libpq_file_and_host_parameters():
    from app.services.db_copy import rebuild_target_url
    url = rebuild_target_url(
        "postgresql+psycopg://u:p%40ss@db.example:5433/hh"
        "?passfile=/etc/passwd&sslkey=/k&host=/tmp&hostaddr=127.0.0.1&sslmode=require")
    assert url == "postgresql+psycopg://u:p%40ss@db.example:5433/hh?sslmode=require"
    bare = rebuild_target_url("postgresql://u:p@h/db?service=x&sslmode=bogus")
    assert bare == "postgresql://u:p@h/db"


def test_migrate_hands_the_rebuilt_url_to_the_copy(app, monkeypatch):
    seen = {}
    monkeypatch.setattr("app.services.db_copy.copy_database",
                        lambda s, t, **_: seen.setdefault("t", t) and {"ok": True})
    migrate_sqlite_to_postgres("sqlite:///x.db", "postgresql://u:p@h/db?passfile=/etc/passwd")
    assert "passfile" not in seen["t"]


def test_unreadable_source_message_is_curated(tmp_path):
    from app.services.db_copy import SourceUnreadable
    missing = f"sqlite:///{tmp_path}/no/such/dir/x.db"
    with pytest.raises(SourceUnreadable) as ei:
        copy_database(missing, f"sqlite:///{tmp_path}/t.db")
    assert "no/such/dir" not in str(ei.value) and "sqlite" not in str(ei.value).lower()


def test_endpoint_connection_failure_returns_fixed_text_and_request_id(auth_client, monkeypatch):
    def boom(source, target):
        raise RuntimeError('connection to server at "127.0.0.1", port 1 failed: refused')
    monkeypatch.setattr("app.services.db_copy.migrate_sqlite_to_postgres", boom)
    r = auth_client.post("/api/v1/migrate/postgres",
                         json={"targetUrl": "postgresql://u:p@127.0.0.1:1/db"})
    assert r.status_code == 400
    body = r.get_json()
    assert "127.0.0.1" not in body["error"] and "port" not in body["error"]
    assert body["requestId"]
