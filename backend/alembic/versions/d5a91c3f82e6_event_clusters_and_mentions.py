"""event story clusters and non-instrument entity mentions

Revision ID: d5a91c3f82e6
Revises: b73e19a4c620

Additive-only: creates event_clusters and event_entity_mentions and adds
nullable cluster columns to news_events. Existing events keep
cluster_id=NULL (legacy unclustered) - nothing is backfilled, merged or
deleted, and no source records are rewritten.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "d5a91c3f82e6"
down_revision: Union[str, None] = "b73e19a4c620"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "event_clusters",
        sa.Column("canonical_event_id", sa.String(length=36), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("event_category", sa.String(length=64), nullable=False),
        sa.Column("first_published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_count", sa.Integer(), nullable=False),
        sa.Column("member_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("metadata", JSON, nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["canonical_event_id"], ["news_events.id"], name=op.f("fk_event_clusters_canonical_event_id_news_events")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_event_clusters")),
    )
    with op.batch_alter_table("news_events") as batch_op:
        batch_op.add_column(sa.Column("cluster_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("cluster_relation", sa.String(length=24), nullable=True))
        batch_op.create_foreign_key(
            op.f("fk_news_events_cluster_id_event_clusters"), "event_clusters", ["cluster_id"], ["id"]
        )
        batch_op.create_index("ix_news_events_cluster_id", ["cluster_id"], unique=False)

    op.create_table(
        "event_entity_mentions",
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("mention_text", sa.String(length=255), nullable=False),
        sa.Column("mention_type", sa.String(length=32), nullable=False),
        sa.Column("resolved_instrument_id", sa.String(length=36), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("resolution_state", sa.String(length=16), nullable=False),
        sa.Column("evidence", JSON, nullable=False),
        sa.Column("review_status", sa.String(length=16), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["news_events.id"], name=op.f("fk_event_entity_mentions_event_id_news_events")),
        sa.ForeignKeyConstraint(["resolved_instrument_id"], ["instruments.id"], name=op.f("fk_event_entity_mentions_resolved_instrument_id_instruments")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_event_entity_mentions")),
    )
    with op.batch_alter_table("event_entity_mentions") as batch_op:
        batch_op.create_index("ix_event_entity_mentions_event", ["event_id"], unique=False)
        batch_op.create_index(op.f("ix_event_entity_mentions_mention_type"), ["mention_type"], unique=False)
        batch_op.create_index(op.f("ix_event_entity_mentions_resolution_state"), ["resolution_state"], unique=False)
        batch_op.create_index(op.f("ix_event_entity_mentions_review_status"), ["review_status"], unique=False)


def downgrade() -> None:
    op.drop_table("event_entity_mentions")
    with op.batch_alter_table("news_events") as batch_op:
        batch_op.drop_index("ix_news_events_cluster_id")
        batch_op.drop_constraint(op.f("fk_news_events_cluster_id_event_clusters"), type_="foreignkey")
        batch_op.drop_column("cluster_relation")
        batch_op.drop_column("cluster_id")
    op.drop_table("event_clusters")
