"""dispatch_state — per-group digest dispatch state (idea 215)

Purely additive (expand-only): one new table, no existing table touched, no
backfill. One row per group (``group_id`` is the natural primary key) holding
the sha256 fingerprint of the last delivered digest, so an unchanged digest
can be skipped. Plain ``DateTime`` (naive UTC), matching every other timestamp
column — see app/timeutil.py.

Idempotent create, 0007-style: the 0001 metadata baseline builds this table
on fresh/adopted DBs, so this delta only adds it to DBs stamped before the
model existed. The shape must match the model exactly, or fresh and adopted
DBs drift apart — tests/test_migrations.py compares the recreated table
against the baseline's metadata-built one across a downgrade/upgrade cycle.

Revision ID: 0021_dispatch_state
Revises: 0020_auth_lifecycle
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "0021_dispatch_state"
down_revision = "0020_auth_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "dispatch_state" in insp.get_table_names():
        return
    op.create_table(
        "dispatch_state",
        sa.Column("group_id", sa.String(36), sa.ForeignKey("groups.id"),
                  primary_key=True, nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("last_sent_at", sa.DateTime(), nullable=False),
        sa.Column("last_nudge_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "dispatch_state" in insp.get_table_names():
        op.drop_table("dispatch_state")