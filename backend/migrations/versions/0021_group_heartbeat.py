"""groups.heartbeat_url — digest dead-man's-switch storage

One optional per-group URL the digest pings after delivery (no ping -> the
monitor alerts). Nullable on purpose — NULL means "feature off", which is
every install today, so this is a pure additive no-op on upgrade. It is
token-bearing like Notifier.url, hence String(2048), and is NEVER echoed by
group_out — the only serialization surface is the redacted owner-only GET.

It lives on the group row, not AppSetting: that store is instance-global
(see Group.vault_passphrase_hash's comment), and this is one household's URL.

The 0001 baseline's upgrade() runs create_all from LIVE metadata, so a fresh
DB already has the column when this revision runs — both directions are
guarded by an inspector check (same discipline as 0020), which also keeps the
legacy adoption path (create_all no-op + stamp + upgrade) safe.

The DOWNGRADE needs the FK dance: dropping a column on SQLite REBUILDS the
table, and groups is FK-referenced by most of the schema while this app
enforces foreign keys — same hazard 0015/0016/0018/0020 guard against.

Revision ID: 0021_group_heartbeat
Revises: 0020_auth_lifecycle
Create Date: 2026-12-17
"""
import sqlalchemy as sa
from alembic import op

revision = "0021_group_heartbeat"
down_revision = "0020_auth_lifecycle"
branch_labels = None
depends_on = None


def _columns(table) -> set:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if "heartbeat_url" not in _columns("groups"):
        op.add_column("groups", sa.Column(
            "heartbeat_url", sa.String(2048), nullable=True))


def downgrade() -> None:
    if "heartbeat_url" not in _columns("groups"):
        return
    is_sqlite = op.get_bind().dialect.name == "sqlite"
    if is_sqlite:
        with op.get_context().autocommit_block():
            op.execute('DROP TABLE IF EXISTS "_alembic_tmp_groups"')
            op.execute("PRAGMA foreign_keys=OFF")
    try:
        with op.batch_alter_table("groups") as batch:
            batch.drop_column("heartbeat_url")
    finally:
        if is_sqlite:
            with op.get_context().autocommit_block():
                op.execute("PRAGMA foreign_keys=ON")