"""chat_sessions.user_id: a chat belongs to the member who started it (HH-09)

Before this, a chat session was scoped to the household only, so any member could
read, delete and post into another member's conversation — and what they posted was
replayed to the model as that person's own words.

Existing rows keep user_id NULL. They are "legacy" sessions, readable only by the
household's owners (api/chat.py). Assigning them to the earliest owner instead would
claim to know who wrote them; it doesn't, and owners could already read every chat,
so NULL-for-owners exposes nothing new and misattributes nothing.

Nullable, so no server_default is needed: create_all and this migration agree (NULL).
Idempotent (skips if present). The downgrade needs the same FK dance as 0017:
dropping a column on SQLite REBUILDS the table, and chat_sessions is FK-referenced by
chat_messages while this app enforces foreign keys.

Revision ID: 0021_chat_session_user
Revises: 0020_auth_lifecycle
Create Date: 2026-12-25
"""
import sqlalchemy as sa
from alembic import op

revision = "0021_chat_session_user"
down_revision = "0020_auth_lifecycle"
branch_labels = None
depends_on = None

_INDEX = "ix_chat_sessions_user_id"


def _columns(table) -> set:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _indexes(table) -> set:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return set()
    return {i["name"] for i in insp.get_indexes(table)}


def upgrade() -> None:
    if "user_id" not in _columns("chat_sessions"):
        if op.get_bind().dialect.name == "sqlite":
            # Alembic won't ALTER in a constraint on SQLite, but SQLite itself adds
            # a REFERENCES column in place when its default is NULL — no rebuild,
            # and the same FK create_all gives a fresh database. A constant: no
            # identifier is composed.
            op.execute("ALTER TABLE chat_sessions ADD COLUMN user_id VARCHAR(36) "
                       "REFERENCES users (id)")
        else:
            op.add_column("chat_sessions", sa.Column(
                "user_id", sa.String(length=36),
                sa.ForeignKey("users.id", name="fk_chat_sessions_user_id_users"),
                nullable=True))
    if _INDEX not in _indexes("chat_sessions"):
        op.create_index(_INDEX, "chat_sessions", ["user_id"])


def downgrade() -> None:
    if "user_id" not in _columns("chat_sessions"):
        return
    if _INDEX in _indexes("chat_sessions"):
        op.drop_index(_INDEX, table_name="chat_sessions")
    is_sqlite = op.get_bind().dialect.name == "sqlite"
    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute('DROP TABLE IF EXISTS "_alembic_tmp_chat_sessions"')
            op.execute("PRAGMA foreign_keys=OFF")
    try:
        with op.batch_alter_table("chat_sessions") as batch:
            batch.drop_column("user_id")
    finally:
        if is_sqlite:
            with op.get_context().autocommit_block():
                op.execute("PRAGMA foreign_keys=ON")
