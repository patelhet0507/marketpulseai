"""SEBI disclaimer: web acknowledgements + daily Telegram deliveries

Revision ID: a7c3e9d24f51
Revises: e9f8a0b1c2d3

- disclaimer_acknowledgements: one row per (user, login family, version) so
  the web disclaimer is acknowledged once per login and re-shown on the next.
- telegram_disclaimer_deliveries: one row per (user, delivery_date, version)
  making daily Telegram disclaimer delivery idempotent across restarts and
  concurrent scheduler instances.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7c3e9d24f51"
down_revision: Union[str, None] = "e9f8a0b1c2d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "disclaimer_acknowledgements",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("family_id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=True),
        sa.Column("disclaimer_version", sa.String(length=16), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "family_id", "disclaimer_version",
            name="uq_disclaimer_ack_user_family_version",
        ),
    )
    op.create_index(
        "ix_disclaimer_ack_user_family", "disclaimer_acknowledgements",
        ["user_id", "family_id"], unique=False,
    )
    op.create_table(
        "telegram_disclaimer_deliveries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("link_id", sa.String(length=36), nullable=True),
        sa.Column("telegram_user_id", sa.String(length=64), nullable=True),
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column("delivery_date", sa.Date(), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("disclaimer_version", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("provider_message_id", sa.String(length=64), nullable=True),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["link_id"], ["telegram_links.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "delivery_date", "disclaimer_version",
            name="uq_telegram_disclaimer_user_date",
        ),
    )
    op.create_index(
        "ix_telegram_disclaimer_pending", "telegram_disclaimer_deliveries",
        ["status", "scheduled_for"], unique=False,
    )
    op.create_index(
        "ix_telegram_disclaimer_user_date", "telegram_disclaimer_deliveries",
        ["user_id", "delivery_date"], unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_telegram_disclaimer_user_date", table_name="telegram_disclaimer_deliveries")
    op.drop_index("ix_telegram_disclaimer_pending", table_name="telegram_disclaimer_deliveries")
    op.drop_table("telegram_disclaimer_deliveries")
    op.drop_index("ix_disclaimer_ack_user_family", table_name="disclaimer_acknowledgements")
    op.drop_table("disclaimer_acknowledgements")
