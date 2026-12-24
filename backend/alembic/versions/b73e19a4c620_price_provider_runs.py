"""persist price-provider outcomes and provenance

Revision ID: b73e19a4c620
Revises: 8a1f2c4d6e90

Additive operational history for price-provider success, empty and failure
states. No provider is probed by the migration.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "b73e19a4c620"
down_revision: Union[str, None] = "8a1f2c4d6e90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "price_provider_runs",
        sa.Column("provider_key", sa.String(length=64), nullable=False),
        sa.Column("instrument_id", sa.String(length=36), nullable=True),
        sa.Column("symbol", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("records_received", sa.Integer(), nullable=False),
        sa.Column("records_stored", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("capabilities", JSON, nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"], name=op.f("fk_price_provider_runs_instrument_id_instruments")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_provider_runs")),
    )
    with op.batch_alter_table("price_provider_runs") as batch_op:
        batch_op.create_index("ix_price_provider_runs_provider_started", ["provider_key", "started_at"], unique=False)
        batch_op.create_index("ix_price_provider_runs_instrument_started", ["instrument_id", "started_at"], unique=False)


def downgrade() -> None:
    op.drop_table("price_provider_runs")
