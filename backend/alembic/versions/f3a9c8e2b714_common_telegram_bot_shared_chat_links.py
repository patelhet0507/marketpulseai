"""common telegram bot: allow one chat to link to multiple accounts

Revision ID: f3a9c8e2b714
Revises: e7b3c9a45d18

Replace the globally-unique chat_id index with a non-unique index plus a
composite unique constraint on (user_id, chat_id).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "f3a9c8e2b714"
down_revision: Union[str, None] = "e7b3c9a45d18"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgres():
        # recreate="always" cannot drop the PK on Postgres (telegram_deliveries
        # FK depends on it); direct index/constraint DDL works fine.
        op.drop_index("ix_telegram_links_chat_id", table_name="telegram_links")
        op.create_index("ix_telegram_links_chat_id", "telegram_links", ["chat_id"], unique=False)
        op.create_unique_constraint("uq_telegram_link_user_chat", "telegram_links", ["user_id", "chat_id"])
    else:
        with op.batch_alter_table("telegram_links", recreate="always") as batch_op:
            batch_op.drop_index("ix_telegram_links_chat_id")
            batch_op.create_index("ix_telegram_links_chat_id", ["chat_id"], unique=False)
            batch_op.create_unique_constraint("uq_telegram_link_user_chat", ["user_id", "chat_id"])


def downgrade() -> None:
    if _is_postgres():
        op.drop_constraint("uq_telegram_link_user_chat", "telegram_links", type_="unique")
        op.drop_index("ix_telegram_links_chat_id", table_name="telegram_links")
        op.create_index("ix_telegram_links_chat_id", "telegram_links", ["chat_id"], unique=True)
    else:
        with op.batch_alter_table("telegram_links", recreate="always") as batch_op:
            batch_op.drop_constraint("uq_telegram_link_user_chat", type_="unique")
            batch_op.drop_index("ix_telegram_links_chat_id")
            batch_op.create_index("ix_telegram_links_chat_id", ["chat_id"], unique=True)
