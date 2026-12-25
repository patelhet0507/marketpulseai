"""per-account provider credentials, personal telegram bots, platform owner flag

Revision ID: c7d4e5f6a8b9
Revises: f3a9c8e2b714

Additive only: users.is_platform_owner (default false, no backfill guessing),
provider_credentials (encrypted per-account provider keys), and
telegram_bot_configs (per-account telegram bot tokens, encrypted).
Existing credentials remain platform env configuration, untouched.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c7d4e5f6a8b9"
down_revision: Union[str, None] = "f3a9c8e2b714"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users", recreate="always") as batch_op:
        batch_op.add_column(
            sa.Column("is_platform_owner", sa.Boolean(), nullable=False, server_default=sa.false())
        )

    op.create_table(
        "provider_credentials",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("encrypted_value", sa.Text(), nullable=False),
        sa.Column("masked_hint", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_provider_credentials_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_credentials")),
        sa.UniqueConstraint("user_id", "provider", "label", name="uq_provider_credentials_user_provider_label"),
    )
    with op.batch_alter_table("provider_credentials") as batch_op:
        batch_op.create_index("ix_provider_credentials_user_provider", ["user_id", "provider"], unique=False)

    op.create_table(
        "telegram_bot_configs",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("encrypted_token", sa.Text(), nullable=False),
        sa.Column("webhook_secret_hash", sa.String(length=64), nullable=True),
        sa.Column("bot_username", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_telegram_bot_configs_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_bot_configs")),
    )
    with op.batch_alter_table("telegram_bot_configs") as batch_op:
        batch_op.create_index("ix_telegram_bot_configs_user_id", ["user_id"], unique=True)


def downgrade() -> None:
    op.drop_table("telegram_bot_configs")
    op.drop_table("provider_credentials")
    with op.batch_alter_table("users", recreate="always") as batch_op:
        batch_op.drop_column("is_platform_owner")
