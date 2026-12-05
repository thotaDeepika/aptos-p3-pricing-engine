"""add rule_version and cart_snapshot columns

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05
"""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "promotion_rules",
        sa.Column("rule_version", sa.Integer(), nullable=False,
                  server_default="1"),
    )
    op.add_column(
        "quotes",
        sa.Column("rule_version", sa.Integer(), nullable=False,
                  server_default="1"),
    )
    op.add_column(
        "quotes",
        sa.Column("cart_snapshot", sa.JSON(), nullable=True),
    )
    op.create_index(
        "ix_rules_version",
        "promotion_rules",
        ["rule_version", "enabled"],
    )


def downgrade() -> None:
    op.drop_index("ix_rules_version", table_name="promotion_rules")
    op.drop_column("quotes", "cart_snapshot")
    op.drop_column("quotes", "rule_version")
    op.drop_column("promotion_rules", "rule_version")
