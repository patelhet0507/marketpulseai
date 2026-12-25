"""centralized telegram group: identities, verifications, memberships, group deliveries

Revision ID: d8e6f7a9b0c1
Revises: c7d4e5f6a8b9

Additive only. Existing per-user links/preferences/deliveries are preserved;
group configuration itself stays in backend env (TELEGRAM_GROUP_CHAT_ID).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "d8e6f7a9b0c1"
down_revision: Union[str, None] = "c7d4e5f6a8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "telegram_identities",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("telegram_user_id", sa.String(length=64), nullable=False),
        sa.Column("telegram_username", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_telegram_identities_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_identities")),
    )
    with op.batch_alter_table("telegram_identities") as batch_op:
        batch_op.create_index("ix_telegram_identities_user_id", ["user_id"], unique=True)
        batch_op.create_index("ix_telegram_identities_telegram_user_id", ["telegram_user_id"], unique=True)

    op.create_table(
        "telegram_verifications",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_telegram_verifications_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_verifications")),
    )
    with op.batch_alter_table("telegram_verifications") as batch_op:
        batch_op.create_index("ix_telegram_verifications_code_hash", ["code_hash"], unique=True)
        batch_op.create_index(op.f("ix_telegram_verifications_user_id"), ["user_id"], unique=False)

    op.create_table(
        "telegram_memberships",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("telegram_user_id", sa.String(length=64), nullable=True),
        sa.Column("group_chat_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("invite_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_telegram_memberships_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_memberships")),
        sa.UniqueConstraint("user_id", "group_chat_id", name="uq_telegram_membership_user_group"),
    )
    with op.batch_alter_table("telegram_memberships") as batch_op:
        batch_op.create_index("ix_telegram_memberships_telegram_user_id", ["telegram_user_id"], unique=False)

    op.create_table(
        "telegram_group_deliveries",
        sa.Column("notification_id", sa.String(length=36), nullable=True),
        sa.Column("group_chat_id", sa.String(length=64), nullable=False),
        sa.Column("dedup_key", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("provider_message_id", sa.String(length=64), nullable=True),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata", JSON, nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"], name=op.f("fk_telegram_group_deliveries_notification_id_notifications")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_group_deliveries")),
        sa.UniqueConstraint("dedup_key", name="uq_telegram_group_delivery_dedup"),
    )
    with op.batch_alter_table("telegram_group_deliveries") as batch_op:
        batch_op.create_index("ix_telegram_group_deliveries_pending", ["status", "scheduled_for"], unique=False)


def downgrade() -> None:
    op.drop_table("telegram_group_deliveries")
    op.drop_table("telegram_memberships")
    op.drop_table("telegram_verifications")
    op.drop_table("telegram_identities")
