"""store pending group invitation link for revocation

Revision ID: e9f8a0b1c2d3
Revises: d8e6f7a9b0c1

Adds telegram_memberships.invite_link so superseded/consumed one-time
invitation links can be revoked via the Bot API. Plain ADD COLUMN works
on Postgres and SQLite alike.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e9f8a0b1c2d3"
down_revision: Union[str, None] = "d8e6f7a9b0c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("telegram_memberships", sa.Column("invite_link", sa.String(length=512), nullable=True))


def downgrade() -> None:
    op.drop_column("telegram_memberships", "invite_link")
