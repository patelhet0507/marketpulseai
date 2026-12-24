"""track early closes and calendar provenance

Revision ID: 8a1f2c4d6e90
Revises: c4d7e91a2b63

Additive-only exchange calendar fields. Existing dates remain unchanged and
are tagged as unverified/unknown rather than being presented as official.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "8a1f2c4d6e90"
down_revision: Union[str, None] = "c4d7e91a2b63"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("market_calendars") as batch_op:
        batch_op.add_column(sa.Column("is_early_close", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("calendar_source", sa.String(length=64), nullable=False, server_default="unknown"))
    with op.batch_alter_table("market_calendars") as batch_op:
        batch_op.alter_column("is_early_close", server_default=None)
        batch_op.alter_column("calendar_source", server_default=None)


def downgrade() -> None:
    with op.batch_alter_table("market_calendars") as batch_op:
        batch_op.drop_column("calendar_source")
        batch_op.drop_column("is_early_close")
