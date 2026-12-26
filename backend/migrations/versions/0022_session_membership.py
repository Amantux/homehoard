"""users.sessions_valid_after + vault_attempts + hashed invitation tokens

sessions_valid_after: a JWT issued before this instant is refused, so signing
out also signs out a copy of the token someone else holds. Nullable on purpose:
NULL means "never signed out", which is exactly today's behaviour, so this is a
pure additive no-op on upgrade.

vault_attempts: failed vault-passphrase guesses per user / per household, kept
in the database so every gunicorn worker shares the count and a restart doesn't
reset it. A new, empty table.

group_invitations.token: from now on the sha256 hex of the token, like API keys,
so the database no longer holds a usable way into a household. Existing rows are
hashed IN PLACE, so pending invitations keep working. Idempotent: a raw token is
32 url-safe characters and a hash is 64 hex digits, and only non-hashes are
touched. The DOWNGRADE cannot recover a raw token from its hash: it leaves the
hashes, so invitations pending at that point stop working and must be re-issued.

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
import hashlib
import re

import sqlalchemy as sa
from alembic import op

revision = "0022_session_membership"
down_revision = "0021_chat_session_user"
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
    if "vault_attempts" not in _tables():
        op.create_table(
            "vault_attempts",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("scope_key", sa.String(length=80), nullable=False),
            sa.Column("failures", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_failed_at", sa.DateTime(), nullable=True),
            sa.Column("locked_until", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_vault_attempts_scope_key", "vault_attempts", ["scope_key"],
                        unique=True)
    _hash_invitation_tokens()


_HASHED = re.compile(r"[0-9a-f]{64}")


def _hash_invitation_tokens() -> None:
    if "token" not in _columns("group_invitations"):
        return
    inv = sa.table("group_invitations", sa.column("id", sa.String), sa.column("token", sa.String))
    bind = op.get_bind()
    for row in bind.execute(sa.select(inv.c.id, inv.c.token)).all():
        token = row.token or ""
        if _HASHED.fullmatch(token):
            continue
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        bind.execute(inv.update().where(inv.c.id == row.id).values(token=digest))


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
    if "vault_attempts" in _tables():
        op.drop_table("vault_attempts")
    _drop_column("users", "sessions_valid_after")
