"""0021 adds chat_sessions.user_id: upgrade -> downgrade -> upgrade keeps every chat,
and a pre-0021 chat comes back as a legacy (NULL-owner) session."""
import os

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import inspect, text

from app.extensions import db
from app.models import ChatMessage, ChatSession, Group


def _cfg(url):
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AlembicConfig(os.path.join(backend, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend, "migrations"))
    cfg.attributes["url"] = url
    return cfg


def _cols():
    return {c["name"] for c in inspect(db.engine).get_columns("chat_sessions")}


def _round_trip(app):
    with app.app_context():
        g = Group(name="H", currency="USD")
        db.session.add(g)
        db.session.flush()
        s = ChatSession(title="old chat", group_id=g.id)
        db.session.add(s)
        db.session.flush()
        db.session.add(ChatMessage(role="user", content="hi", position=0, session_id=s.id))
        db.session.commit()
        sid = s.id
        cfg = _cfg(app.config["SQLALCHEMY_DATABASE_URI"])
        db.session.remove()
        db.engine.dispose()

        command.downgrade(cfg, "0020_auth_lifecycle")
        assert "user_id" not in _cols()
        command.upgrade(cfg, "head")
        assert "user_id" in _cols()
        command.upgrade(cfg, "head")  # idempotent: nothing left to do

        with db.engine.connect() as c:
            row = c.execute(text("SELECT title, user_id FROM chat_sessions WHERE id = :i"),
                            {"i": sid}).one()
            n = c.execute(text("SELECT count(*) FROM chat_messages WHERE session_id = :i"),
                          {"i": sid}).scalar()
        assert row.title == "old chat" and row.user_id is None and n == 1
        assert "ix_chat_sessions_user_id" in {
            i["name"] for i in inspect(db.engine).get_indexes("chat_sessions")}


def test_0021_round_trip_sqlite(app):
    _round_trip(app)


@pytest.mark.skipif(not os.environ.get("HH_TEST_PG_URL"),
                    reason="set HH_TEST_PG_URL to a throwaway Postgres to run")
def test_0021_round_trip_postgres(monkeypatch):
    from app import create_app
    monkeypatch.setenv("HBOX_DATABASE_URL", os.environ["HH_TEST_PG_URL"])
    _round_trip(create_app())
