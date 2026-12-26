"""users.must_change_password: a temporary password that is good for one thing

An owner, or the reset command, gives a person a temporary password. Until they choose
their own, their session can do nothing else (auth.enforce_password_change). False for
every existing account, so the upgrade changes nothing.

Idempotent, with a real downgrade. Dropping a column on SQLite REBUILDS the table, and
users is FK-referenced while this app enforces foreign keys, so the downgrade suspends
enforcement around it (as 0020 and 0024 do).

Revision ID: 0027_password_reset
Revises: 0026_trash
Create Date: 2026-12-26
"""
import sqlalchemy as sa
from alembic import op

revision = "0027_password_reset"
down_revision = "0026_trash"
branch_labels = None
depends_on = None

_COLUMN = "must_change_password"
_LEFTOVER = "_alembic_tmp_users"  # of a rebuild that was cut short


def _tables() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns() -> set:
    if "users" not in _tables():
        return set()
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("users")}


def upgrade() -> None:
    if _COLUMN not in _columns():
        op.add_column("users", sa.Column(
            _COLUMN, sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    if _COLUMN not in _columns():
        return
    is_sqlite = op.get_bind().dialect.name == "sqlite"
    if is_sqlite:
        if _LEFTOVER in _tables():
            op.drop_table(_LEFTOVER)
        with op.get_context().autocommit_block():
            op.execute("PRAGMA foreign_keys=OFF")
    try:
        with op.batch_alter_table("users") as batch:
            batch.drop_column(_COLUMN)
    finally:
        if is_sqlite:
            with op.get_context().autocommit_block():
                op.execute("PRAGMA foreign_keys=ON")
