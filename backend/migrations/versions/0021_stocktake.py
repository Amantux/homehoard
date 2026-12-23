"""stocktake_session + stocktake_entry — physical inventory counts

Idempotent create (guarded like 0002/0003/0010-0013): the 0001 metadata
baseline builds these tables on fresh/adopted DBs, so this delta only adds
them to DBs stamped before the model existed. The guarded drop makes the
upgrade -> downgrade -> upgrade round-trip safe on both SQLite and Postgres.

Revision ID: 0021_stocktake
Revises: 0020_auth_lifecycle
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = "0021_stocktake"
down_revision = "0020_auth_lifecycle"
branch_labels = None
depends_on = None

# At most one OPEN session per group (cf. uq_jobs_active_per_group_kind).
_OPEN = "status = 'open'"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = insp.get_table_names()
    if "stocktake_session" not in tables:
        op.create_table(
            "stocktake_session",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("started_at", sa.DateTime(), nullable=False),
            sa.Column("finished_at", sa.DateTime(), nullable=True),
            sa.Column("scope_location_id", sa.String(36),
                      sa.ForeignKey("locations.id"), nullable=True),
            sa.Column("scope_bin_id", sa.String(36),
                      sa.ForeignKey("bins.id"), nullable=True),
            sa.Column("group_id", sa.String(36),
                      sa.ForeignKey("groups.id"), nullable=False),
        )
        op.create_index("ix_stocktake_session_group_id", "stocktake_session",
                        ["group_id"])
        op.create_index("uq_stocktake_open_per_group", "stocktake_session",
                        ["group_id"], unique=True,
                        sqlite_where=sa.text(_OPEN),
                        postgresql_where=sa.text(_OPEN))
    if "stocktake_entry" not in tables:
        op.create_table(
            "stocktake_entry",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("outcome", sa.String(16), nullable=False),
            sa.Column("counted_quantity", sa.Numeric(12, 3), nullable=True),
            sa.Column("recorded_at", sa.DateTime(), nullable=False),
            sa.Column("session_id", sa.String(36),
                      sa.ForeignKey("stocktake_session.id"), nullable=False),
            sa.Column("item_id", sa.String(36),
                      sa.ForeignKey("items.id", ondelete="CASCADE"), nullable=False),
        )
        op.create_index("ix_stocktake_entry_session_id", "stocktake_entry",
                        ["session_id"])
        op.create_index("ix_stocktake_entry_item_id", "stocktake_entry",
                        ["item_id"])
        # Re-scanning an item updates its entry: one row per session+item.
        op.create_index("uq_stocktake_entry_session_item", "stocktake_entry",
                        ["session_id", "item_id"], unique=True)


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = insp.get_table_names()
    if "stocktake_entry" in tables:
        op.drop_table("stocktake_entry")
    if "stocktake_session" in tables:
        op.drop_table("stocktake_session")