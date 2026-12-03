"""attention_acks — snooze / acknowledge a household alert for one item

One row per (group, kind, item): kind is the alert family
('checkout' | 'restock' | 'warranty' | 'maintenance'), item_id the referenced
item. A pure ack (until_date NULL) closes the alert; a snooze sets until_date
into the future so the digest stops nagging until then. The (group_id, kind,
item_id) unique constraint makes a re-ack an upsert (update the row, fresh
acked_at / reason / until_date) rather than a second ack.

Revision ID: 0021_attention_acks
Revises: 0020_auth_lifecycle
Create Date: 2026-11-27
"""
import sqlalchemy as sa
from alembic import op

revision = "0021_attention_acks"
down_revision = "0020_auth_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    if "attention_acks" in tables:
        return
    op.create_table(
        "attention_acks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("acked_at", sa.DateTime(), nullable=False),
        sa.Column("until_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("group_id", sa.String(36), sa.ForeignKey("groups.id"), nullable=False),
        sa.Column("item_id", sa.String(36), sa.ForeignKey("items.id"), nullable=False),
        sa.UniqueConstraint(
            "group_id", "kind", "item_id", name="uq_attention_acks_group_kind_item",
        ),
    )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    if "attention_acks" not in tables:
        return
    op.drop_table("attention_acks")
