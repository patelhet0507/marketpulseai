"""common telegram bot: allow one chat to link to multiple accounts

Revision ID: f3a9c8e2b714
Revises: e7b3c9a45d18

The bot is a single common bot (one TELEGRAM_BOT_TOKEN for the whole
deployment). Previously telegram_links.chat_id was globally unique, so a
Telegram chat could only ever be connected to one MarketPulse account.
Replace that unique index with a non-unique chat index plus a composite
unique constraint on (user_id, chat_id).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "f3a9c8e2b714"
down_revision: Union[str, None] = "e7b3c9a45d18"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("telegram_links", recreate="always") as batch_op:
        batch_op.drop_index("ix_telegram_links_chat_id")
        batch_op.create_index("ix_telegram_links_chat_id", ["chat_id"], unique=False)
        batch_op.create_unique_constraint("uq_telegram_link_user_chat", ["user_id", "chat_id"])


def downgrade() -> None:
    with op.batch_alter_table("telegram_links", recreate="always") as batch_op:
        batch_op.drop_constraint("uq_telegram_link_user_chat", type_="unique")
        batch_op.drop_index("ix_telegram_links_chat_id")
        batch_op.create_index("ix_telegram_links_chat_id", ["chat_id"], unique=True)
