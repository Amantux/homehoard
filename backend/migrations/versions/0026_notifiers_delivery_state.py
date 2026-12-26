"""notifiers delivery-state columns — expand-only

last_sent_at / last_ok / last_error / consecutive_failures record the outcome
of each notifier's most recent dispatch, for the delivery-status surface that
comes later. All four are NULLABLE with no server defaults and no backfill:
NULL means "never sent", which is exactly today's behaviour. Nothing in this
revision reads or writes them — old code never touches the columns, so an
old binary on a migrated database keeps working (expand phase; the writers
land in a follow-up task).

Plain ``DateTime`` (naive UTC), matching every other timestamp column — see
app/timeutil.py.

Idempotent (skips if present): the metadata-driven baseline (0001) creates
fresh databases from the CURRENT models, which already carry these columns,
so upgrade must be a no-op there — same guard as 0016/0020.

The DOWNGRADE drops exactly these four columns. No table has a foreign key
pointing AT notifiers, so the SQLite table rebuild that batch_alter_table
performs needs no foreign-keys dance — the 0012 precedent (attachments), not
the 0016/0019/0020 one (items/users, which are FK-referenced).

Revision ID: 0026_notifiers_delivery_state
Revises: 0025_stocktake
Create Date: 2026-12-10

Numbered 0026 rather than the 0021 it was authored as: the base branch shipped
0021..0025 while this was in review, so it chains onto the current head.
"""
import sqlalchemy as sa
from alembic import op

revision = "0026_notifiers_delivery_state"
down_revision = "0025_stocktake"
branch_labels = None
depends_on = None

_NEW_COLUMNS = (
    ("last_sent_at", sa.DateTime()),
    ("last_ok", sa.Boolean()),
    ("last_error", sa.String(length=200)),
    ("consecutive_failures", sa.Integer()),
)


def _columns() -> set:
    insp = sa.inspect(op.get_bind())
    if "notifiers" not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns("notifiers")}


def upgrade() -> None:
    present = _columns()
    for column, type_ in _NEW_COLUMNS:
        if column not in present:
            op.add_column("notifiers", sa.Column(column, type_, nullable=True))


def downgrade() -> None:
    present = [column for column, _ in _NEW_COLUMNS if column in _columns()]
    if not present:
        return
    with op.batch_alter_table("notifiers") as batch:
        for column in present:
            batch.drop_column(column)