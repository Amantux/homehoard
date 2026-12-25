"""users.sessions_valid_after — sign-out revokes the user's older sessions

sessions_valid_after: a JWT issued before this instant is refused, so signing
out also signs out a copy of the token someone else holds. Nullable on purpose:
NULL means "never signed out", which is exactly today's behaviour, so this is a
pure additive no-op on upgrade.

Plain ``DateTime`` (naive UTC), matching every other timestamp column — see
app/timeutil.py.

Idempotent (skips anything already present) with a real downgrade. Dropping a
column on SQLite REBUILDS the table, and users is FK-referenced by most of the
schema while this app enforces foreign keys, so the downgrade suspends
enforcement around the rebuild — same hazard 0015/0020 guard against.
Identifiers in raw SQL go through the dialect's quoting, never an f-string.

Revision ID: 0022_session_membership
Revises: 0020_auth_lifecycle
Create Date: 2026-12-25
"""
import sqlalchemy as sa
from alembic import op

revision = "0022_session_membership"
down_revision = "0020_auth_lifecycle"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _tables() -> set:
    return set(_inspector().get_table_names())


def _columns(table) -> set:
    if table not in _tables():
        return set()
    return {c["name"] for c in _inspector().get_columns(table)}


def _quote(name: str) -> str:
    return op.get_bind().dialect.identifier_preparer.quote(name)


def upgrade() -> None:
    if "sessions_valid_after" not in _columns("users"):
        op.add_column("users", sa.Column("sessions_valid_after", sa.DateTime(), nullable=True))


def _drop_column(table: str, column: str) -> None:
    if column not in _columns(table):
        return
    is_sqlite = op.get_bind().dialect.name == "sqlite"
    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute(f"DROP TABLE IF EXISTS {_quote('_alembic_tmp_' + table)}")
            op.execute("PRAGMA foreign_keys=OFF")
    try:
        with op.batch_alter_table(table) as batch:
            batch.drop_column(column)
    finally:
        if is_sqlite:
            with op.get_context().autocommit_block():
                op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    _drop_column("users", "sessions_valid_after")
