"""security hardening additions

Revision ID: b3e8f12c9d41
Revises: 014772aaaeb8

Backfills pre-existing single-user records onto a bootstrap OWNER account,
adds saved research, token kinds and job ownership tracking.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b3e8f12c9d41"
down_revision: Union[str, None] = "014772aaaeb8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OWNER_ID = "00000000-0000-4000-8000-000000000001"
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def upgrade() -> None:
    # Ensure a legacy owner exists without overwriting real accounts.
    # Boolean literals must match the dialect: Postgres rejects integer 1/0
    # for BOOLEAN columns, while SQLite accepts (and stores) integer 1.
    bind = op.get_bind()
    true_val = "TRUE" if bind.dialect.name == "postgresql" else "1"
    op.execute(
        sa.text(
            "INSERT INTO users (id, email, password_hash, display_name, role, is_active, is_verified, "
            "token_version, failed_login_count, created_at, updated_at) "
            "SELECT :id, 'owner@marketpulse.local', '!bootstrap-owner-password-disabled', "
            f"'Owner', 'OWNER', {true_val}, {true_val}, 0, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP "
            "WHERE NOT EXISTS (SELECT 1 FROM users)"
        ).bindparams(id=OWNER_ID)
    )
    # Pick the existing OWNER if accounts were already created.
    op.execute(
        sa.text(
            "UPDATE watchlists SET user_id = (SELECT id FROM users WHERE role='OWNER' ORDER BY created_at LIMIT 1) "
            "WHERE user_id IS NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE notifications SET user_id = (SELECT id FROM users WHERE role='OWNER' ORDER BY created_at LIMIT 1) "
            "WHERE user_id IS NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE user_settings SET user_id = (SELECT id FROM users WHERE role='OWNER' ORDER BY created_at LIMIT 1) "
            "WHERE user_id IS NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE experiment_runs SET owner_user_id = (SELECT id FROM users WHERE role='OWNER' ORDER BY created_at LIMIT 1) "
            "WHERE owner_user_id IS NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE api_tokens SET user_id = (SELECT id FROM users WHERE role='OWNER' ORDER BY created_at LIMIT 1) "
            "WHERE user_id IS NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE audit_logs SET user_id = (SELECT id FROM users WHERE role='OWNER' ORDER BY created_at LIMIT 1) "
            "WHERE user_id IS NULL"
        )
    )
    op.execute(sa.text("UPDATE api_tokens SET prefix = substr(token_hash, 1, 12) WHERE prefix IS NULL"))

    # Now that every pre-existing row has an owner, enforce NOT NULL safely.
    for table, column, col_type in (
        ("watchlists", "user_id", sa.String(length=36)),
        ("notifications", "user_id", sa.String(length=36)),
        ("user_settings", "user_id", sa.String(length=36)),
    ):
        with op.batch_alter_table(table, naming_convention=NAMING) as batch:
            batch.alter_column(column, existing_type=col_type, nullable=False)

    with op.batch_alter_table("api_tokens", naming_convention=NAMING) as batch:
        batch.add_column(sa.Column("kind", sa.String(length=24), nullable=False, server_default="worker"))

    with op.batch_alter_table("ml_jobs", naming_convention=NAMING) as batch:
        batch.add_column(sa.Column("owner_user_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("claimed_token_id", sa.String(length=36), nullable=True))
        batch.create_index("ix_ml_jobs_owner", ["owner_user_id"], unique=False)
        batch.create_foreign_key(op.f("fk_ml_jobs_owner_user_id_users"), "users", ["owner_user_id"], ["id"])
        batch.create_foreign_key(
            op.f("fk_ml_jobs_claimed_token_id_api_tokens"), "api_tokens", ["claimed_token_id"], ["id"]
        )

    op.create_table(
        "saved_research",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_saved_research_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_research")),
        sa.UniqueConstraint("user_id", "resource_type", "resource_id", name="uq_saved_research_target"),
    )
    with op.batch_alter_table("saved_research", naming_convention=NAMING) as batch:
        batch.create_index("ix_saved_research_user", ["user_id", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_table("saved_research")
    with op.batch_alter_table("ml_jobs", naming_convention=NAMING) as batch:
        batch.drop_constraint(op.f("fk_ml_jobs_claimed_token_id_api_tokens"), type_="foreignkey")
        batch.drop_constraint(op.f("fk_ml_jobs_owner_user_id_users"), type_="foreignkey")
        batch.drop_index("ix_ml_jobs_owner")
        batch.drop_column("claimed_token_id")
        batch.drop_column("owner_user_id")
    with op.batch_alter_table("api_tokens", naming_convention=NAMING) as batch:
        batch.drop_column("kind")
