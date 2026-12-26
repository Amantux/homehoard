"""stocktakes + stocktake_lines: counting a location or a bin

Two new, empty tables, so the upgrade changes nothing for existing rows. A count
goes with its location, bin or household (ON DELETE CASCADE), so a place that was
ever counted can still be deleted; a line goes with its item, and outlives its
placement (SET NULL) to say the placement is gone. The partial unique indexes
allow one OPEN count per place.

Idempotent (each table is created only if absent: the 0001 metadata baseline
already builds both on a fresh database) with a real downgrade.

Revision ID: 0025_stocktake
Revises: 0024_reports_snooze
Create Date: 2026-12-25
"""
import sqlalchemy as sa
from alembic import op

revision = "0025_stocktake"
down_revision = "0024_reports_snooze"
branch_labels = None
depends_on = None

_OPEN = sa.text("status = 'open'")
_QUANTITY = sa.Numeric(12, 3)


def _tables() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _index(name, table, columns, **kw) -> None:
    """Checked apart from its table: an upgrade cut short between the two would
    otherwise never get the index, and one of them is a rule."""
    if name not in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}:
        op.create_index(name, table, columns, **kw)


def _fk(name, target, ondelete, nullable=False):
    return sa.Column(name, sa.String(length=36),
                     sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def upgrade() -> None:
    if "stocktakes" not in _tables():
        op.create_table(
            "stocktakes",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="open"),
            sa.Column("finished_at", sa.DateTime(), nullable=True),
            _fk("group_id", "groups.id", "CASCADE"),
            _fk("location_id", "locations.id", "CASCADE", nullable=True),
            _fk("bin_id", "bins.id", "CASCADE", nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
    for column in ("group_id", "location_id", "bin_id"):
        _index(f"ix_stocktakes_{column}", "stocktakes", [column])
    for name, column in (("uq_stocktakes_open_location", "location_id"),
                         ("uq_stocktakes_open_bin", "bin_id")):
        _index(name, "stocktakes", [column], unique=True,
               sqlite_where=_OPEN, postgresql_where=_OPEN)
    if "stocktake_lines" not in _tables():
        op.create_table(
            "stocktake_lines",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("counted_quantity", _QUANTITY, nullable=False),
            sa.Column("recorded_quantity", _QUANTITY, nullable=False),
            sa.Column("applied", sa.Boolean(), nullable=False, server_default=sa.false()),
            _fk("stocktake_id", "stocktakes.id", "CASCADE"),
            _fk("item_id", "items.id", "CASCADE"),
            _fk("holding_id", "item_holdings.id", "SET NULL", nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
    for column in ("item_id", "holding_id"):
        _index(f"ix_stocktake_lines_{column}", "stocktake_lines", [column])
    _index("uq_stocktake_lines_holding", "stocktake_lines",
           ["stocktake_id", "holding_id"], unique=True)


def downgrade() -> None:
    for table in ("stocktake_lines", "stocktakes"):  # its indexes go with it
        if table in _tables():
            op.drop_table(table)
