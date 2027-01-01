"""Scalper Mode: saved screens, operator fundamentals, alert rules and watchlist flags.

Revision ID: 9f4b7c2d1a80
Revises: a7c3e9d24f51

Additive only: no existing rows, price history or configuration are deleted.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "9f4b7c2d1a80"
down_revision: Union[str, None] = "a7c3e9d24f51"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("watchlists", sa.Column("is_scalper", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("watchlist_items", sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()))

    op.create_table(
        "scalper_saved_screens",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("query_json", sa.JSON(), nullable=False),
        sa.Column("universe", sa.String(length=16), nullable=False, server_default="nse"),
        sa.Column("timeframe", sa.String(length=8), nullable=False, server_default="5m"),
        sa.Column("is_preset", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "name", name="uq_scalper_screen_user_name"),
    )
    op.create_index("ix_scalper_screens_user", "scalper_saved_screens", ["user_id"])

    op.create_table(
        "instrument_fundamentals",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("instrument_id", sa.String(length=36), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("source_url", sa.String(length=512), nullable=True),
        sa.Column("last_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("market_cap_cr", sa.Float(), nullable=True),
        sa.Column("profit_growth_5y", sa.Float(), nullable=True),
        sa.Column("sales_growth_5y", sa.Float(), nullable=True),
        sa.Column("avg_roe_5y", sa.Float(), nullable=True),
        sa.Column("avg_opm_5y", sa.Float(), nullable=True),
        sa.Column("debt_to_equity", sa.Float(), nullable=True),
        sa.Column("promoter_holding", sa.Float(), nullable=True),
        sa.Column("fii_holding", sa.Float(), nullable=True),
        sa.Column("dii_holding", sa.Float(), nullable=True),
        sa.Column("peg_ratio", sa.Float(), nullable=True),
        sa.Column("raw", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("instrument_id", name="uq_instrument_fundamentals_instrument"),
    )
    op.create_index("ix_fundamentals_updated", "instrument_fundamentals", ["last_updated_at"])

    op.create_table(
        "scalper_alerts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("instrument_id", sa.String(length=36), nullable=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="INFO"),
        sa.Column("cooldown_minutes", sa.Integer(), nullable=False, server_default="15"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_triggered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_observed_value", sa.Float(), nullable=True),
        sa.Column("trigger_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scalper_alerts_user_enabled", "scalper_alerts", ["user_id", "enabled"])

    op.create_table(
        "scalper_alert_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("alert_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("observed_value", sa.Float(), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("telegram_queued", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["alert_id"], ["scalper_alerts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("alert_id", "dedupe_key", name="uq_scalper_alert_dedupe"),
    )
    op.create_index("ix_scalper_alert_events_user_time", "scalper_alert_events", ["user_id", "observed_at"])

    op.create_table(
        "index_constituents",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("index_code", sa.String(length=32), nullable=False),
        sa.Column("exchange", sa.String(length=8), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("company_name", sa.String(length=255), nullable=True),
        sa.Column("dataset_source", sa.String(length=128), nullable=False),
        sa.Column("dataset_url", sa.String(length=512), nullable=True),
        sa.Column("dataset_date", sa.Date(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("index_code", "exchange", "symbol", name="uq_index_constituent"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_index_constituents_index", "index_constituents", ["index_code"])


def downgrade() -> None:
    op.drop_index("ix_index_constituents_index", table_name="index_constituents")
    op.drop_table("index_constituents")
    op.drop_index("ix_scalper_alert_events_user_time", table_name="scalper_alert_events")
    op.drop_table("scalper_alert_events")
    op.drop_index("ix_scalper_alerts_user_enabled", table_name="scalper_alerts")
    op.drop_table("scalper_alerts")
    op.drop_index("ix_fundamentals_updated", table_name="instrument_fundamentals")
    op.drop_table("instrument_fundamentals")
    op.drop_index("ix_scalper_screens_user", table_name="scalper_saved_screens")
    op.drop_table("scalper_saved_screens")
    op.drop_column("watchlist_items", "pinned")
    op.drop_column("watchlists", "is_scalper")
