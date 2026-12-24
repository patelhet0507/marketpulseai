"""security multi-user readiness

Revision ID: 014772aaaeb8
Revises: 6d1aae669cd4

Additive migration creating user accounts, refresh sessions, password recovery
tokens, user ownership columns and structured audit fields while preserving all
existing single-user records.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "014772aaaeb8"
down_revision: Union[str, None] = "6d1aae669cd4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _add_column(table: str, column: sa.Column):
    with op.batch_alter_table(table, naming_convention=NAMING) as batch:
        batch.add_column(column)


def _drop_column(table: str, name: str):
    with op.batch_alter_table(table, naming_convention=NAMING) as batch:
        batch.drop_column(name)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=True),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("token_version", sa.Integer(), nullable=False),
        sa.Column("failed_login_count", sa.Integer(), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    with op.batch_alter_table("users", naming_convention=NAMING) as batch:
        batch.create_index("ix_users_email", ["email"], unique=True)
        batch.create_index("ix_users_role", ["role"], unique=False)

    op.create_table(
        "refresh_tokens",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("family_id", sa.String(length=36), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_id", sa.String(length=36), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_refresh_tokens_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
    )
    with op.batch_alter_table("refresh_tokens", naming_convention=NAMING) as batch:
        batch.create_index("ix_refresh_tokens_family_id", ["family_id"], unique=False)
        batch.create_index("ix_refresh_tokens_user_created", ["user_id", "created_at"], unique=False)
        batch.create_index("ix_refresh_tokens_user_id", ["user_id"], unique=False)

    op.create_table(
        "password_reset_tokens",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_password_reset_tokens_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_password_reset_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_password_reset_tokens_token_hash")),
    )
    with op.batch_alter_table("password_reset_tokens", naming_convention=NAMING) as batch:
        batch.create_index("ix_password_reset_tokens_user_id", ["user_id"], unique=False)

    # Ownership columns (nullable initially so existing rows are never dropped).
    ownership = [
        ("watchlists", "user_id", "ix_watchlists_user_id", False),
        ("notifications", "user_id", "ix_notifications_user_id", False),
        ("user_settings", "user_id", "ix_user_settings_user_key", True),
        ("experiment_runs", "owner_user_id", "ix_experiment_runs_owner_user_id", False),
        ("api_tokens", "user_id", "ix_api_tokens_user_id", False),
        ("audit_logs", "user_id", "ix_audit_logs_user_id", False),
    ]
    for table, column, index, composite in ownership:
        _add_column(table, sa.Column(column, sa.String(length=36), nullable=True))
        with op.batch_alter_table(table, naming_convention=NAMING) as batch:
            batch.create_foreign_key(
                op.f(f"fk_{table}_{column}_users"), "users", [column], ["id"]
            )
            if composite:
                batch.create_unique_constraint("uq_user_settings_user_key", ["user_id", "key"])
                batch.create_index("ix_user_settings_user_key", ["user_id", "key"], unique=False)
            else:
                batch.create_index(index, [column], unique=False)

    _add_column("api_tokens", sa.Column("prefix", sa.String(length=16), nullable=True))
    _add_column("api_tokens", sa.Column("last_used_ip", sa.String(length=64), nullable=True))
    _add_column("api_tokens", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))
    _add_column("api_tokens", sa.Column("revoked_reason", sa.Text(), nullable=True))
    _add_column("api_tokens", sa.Column("rotated_from_id", sa.String(length=36), nullable=True))

    _add_column("audit_logs", sa.Column("outcome", sa.String(length=16), nullable=False, server_default="SUCCESS"))
    _add_column("audit_logs", sa.Column("correlation_id", sa.String(length=64), nullable=True))
    with op.batch_alter_table("audit_logs", naming_convention=NAMING) as batch:
        batch.create_index("ix_audit_logs_action_created", ["action", "created_at"], unique=False)
        batch.create_index("ix_audit_logs_correlation_id", ["correlation_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("audit_logs", naming_convention=NAMING) as batch:
        batch.drop_index("ix_audit_logs_correlation_id")
        batch.drop_index("ix_audit_logs_action_created")
    _drop_column("audit_logs", "correlation_id")
    _drop_column("audit_logs", "outcome")

    for column in ("rotated_from_id", "revoked_reason", "revoked_at", "last_used_ip", "prefix"):
        _drop_column("api_tokens", column)

    for table, column, index, composite in reversed(ownership):
        with op.batch_alter_table(table, naming_convention=NAMING) as batch:
            if composite:
                batch.drop_index("ix_user_settings_user_key")
                batch.drop_constraint("uq_user_settings_user_key", type_="unique")
            else:
                batch.drop_index(index)
            batch.drop_constraint(op.f(f"fk_{table}_{column}_users"), type_="foreignkey")
        _drop_column(table, column)

    op.drop_table("password_reset_tokens")
    op.drop_table("refresh_tokens")
    op.drop_table("users")
