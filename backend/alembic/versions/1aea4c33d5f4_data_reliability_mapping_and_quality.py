"""data reliability, mapping and quality

Revision ID: 1aea4c33d5f4
Revises: fe9f80fe094d
Create Date: 2026-12-24 02:05:45.887615

Adds provider-outcome bookkeeping, instrument lifecycle/provider symbols,
mapping evidence, price quality metadata and the human-review audit trail.
Existing rows are backfilled; nothing is deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = '1aea4c33d5f4'
down_revision: Union[str, None] = 'fe9f80fe094d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), 'postgresql')


def upgrade() -> None:
    # ---- New audit tables ------------------------------------------------
    op.create_table('review_actions',
        sa.Column('item_type', sa.String(length=32), nullable=False),
        sa.Column('item_id', sa.String(length=36), nullable=False),
        sa.Column('decision', sa.String(length=16), nullable=False),
        sa.Column('original_value', JSON, nullable=False),
        sa.Column('corrected_value', JSON, nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('reviewer', sa.String(length=128), nullable=False),
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_review_actions'))
    )
    with op.batch_alter_table('review_actions', schema=None) as batch_op:
        batch_op.create_index('ix_review_actions_item', ['item_type', 'item_id'], unique=False)

    op.create_table('price_data_issues',
        sa.Column('instrument_id', sa.String(length=36), nullable=False),
        sa.Column('source', sa.String(length=64), nullable=False),
        sa.Column('provider_timestamp', sa.DateTime(timezone=True), nullable=True),
        sa.Column('issue_code', sa.String(length=48), nullable=False),
        sa.Column('severity', sa.String(length=16), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('row_data', JSON, nullable=False),
        sa.Column('resolved', sa.Boolean(), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolution_note', sa.Text(), nullable=True),
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['instrument_id'], ['instruments.id'], name=op.f('fk_price_data_issues_instrument_id_instruments')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_price_data_issues'))
    )
    with op.batch_alter_table('price_data_issues', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_price_data_issues_issue_code'), ['issue_code'], unique=False)
        batch_op.create_index('ix_price_issues_instrument_created', ['instrument_id', 'created_at'], unique=False)

    # ---- Event mapping evidence -----------------------------------------
    with op.batch_alter_table('event_entities', schema=None) as batch_op:
        batch_op.add_column(sa.Column('mapping_class', sa.String(length=16), nullable=False, server_default='UNVERIFIED'))
        batch_op.add_column(sa.Column('evidence', JSON, nullable=False, server_default=sa.text("'{}'")))
        batch_op.add_column(sa.Column('review_status', sa.String(length=16), nullable=False, server_default='AUTO'))
        batch_op.create_index(batch_op.f('ix_event_entities_mapping_class'), ['mapping_class'], unique=False)
        batch_op.create_index(batch_op.f('ix_event_entities_review_status'), ['review_status'], unique=False)

    # ---- Instrument master ----------------------------------------------
    with op.batch_alter_table('instruments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('status', sa.String(length=16), nullable=False, server_default='active'))
        batch_op.add_column(sa.Column('asset_type', sa.String(length=24), nullable=False, server_default='equity'))
        batch_op.add_column(sa.Column('provider_symbols', JSON, nullable=False, server_default=sa.text("'{}'")))
        batch_op.add_column(sa.Column('parent_instrument_id', sa.String(length=36), nullable=True))
        batch_op.create_index(batch_op.f('ix_instruments_asset_type'), ['asset_type'], unique=False)
        batch_op.create_index(batch_op.f('ix_instruments_status'), ['status'], unique=False)
        batch_op.create_foreign_key(
            batch_op.f('fk_instruments_parent_instrument_id_instruments'),
            'instruments', ['parent_instrument_id'], ['id'],
        )

    # ---- Price bar quality ----------------------------------------------
    with op.batch_alter_table('price_bars', schema=None) as batch_op:
        batch_op.add_column(sa.Column('collected_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('trading_date', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('adjustment_method', sa.String(length=32), nullable=False, server_default='unknown'))
        batch_op.add_column(sa.Column('validation_status', sa.String(length=16), nullable=False, server_default='VALID'))
        batch_op.add_column(sa.Column('quality_flags', JSON, nullable=False, server_default=sa.text("'[]'")))
        batch_op.create_index(batch_op.f('ix_price_bars_trading_date'), ['trading_date'], unique=False)
        batch_op.create_index(batch_op.f('ix_price_bars_validation_status'), ['validation_status'], unique=False)

    # ---- Provider run bookkeeping ---------------------------------------
    with op.batch_alter_table('source_runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('http_status', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('outcome', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('rate_limited', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('records_received', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('records_accepted', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('records_rejected', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('freshness_seconds', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('duration_ms', sa.Integer(), nullable=True))

    with op.batch_alter_table('sources', schema=None) as batch_op:
        batch_op.add_column(sa.Column('last_attempt_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('last_http_status', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('last_outcome', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('consecutive_failures', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('backoff_until', sa.DateTime(timezone=True), nullable=True))

    # ---- Data backfills (no rows deleted) -------------------------------
    op.execute("UPDATE price_bars SET collected_at = created_at WHERE collected_at IS NULL")
    op.execute(
        "UPDATE event_entities SET mapping_class = CASE "
        "WHEN role = 'subject' AND relevance >= 0.7 THEN 'DIRECT' "
        "WHEN role IN ('subsidiary', 'supplier', 'competitor') THEN 'INDIRECT' "
        "ELSE 'UNVERIFIED' END"
    )
    op.execute("UPDATE instruments SET asset_type = 'index' WHERE ticker LIKE '^%'")
    op.execute(
        "UPDATE sources SET last_attempt_at = COALESCE(last_error_at, last_success_at) "
        "WHERE last_attempt_at IS NULL"
    )


def downgrade() -> None:
    with op.batch_alter_table('sources', schema=None) as batch_op:
        batch_op.drop_column('backoff_until')
        batch_op.drop_column('consecutive_failures')
        batch_op.drop_column('last_outcome')
        batch_op.drop_column('last_http_status')
        batch_op.drop_column('last_attempt_at')

    with op.batch_alter_table('source_runs', schema=None) as batch_op:
        batch_op.drop_column('duration_ms')
        batch_op.drop_column('freshness_seconds')
        batch_op.drop_column('records_rejected')
        batch_op.drop_column('records_accepted')
        batch_op.drop_column('records_received')
        batch_op.drop_column('rate_limited')
        batch_op.drop_column('outcome')
        batch_op.drop_column('http_status')

    with op.batch_alter_table('price_bars', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_price_bars_validation_status'))
        batch_op.drop_index(batch_op.f('ix_price_bars_trading_date'))
        batch_op.drop_column('quality_flags')
        batch_op.drop_column('validation_status')
        batch_op.drop_column('adjustment_method')
        batch_op.drop_column('trading_date')
        batch_op.drop_column('collected_at')

    with op.batch_alter_table('instruments', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_instruments_parent_instrument_id_instruments'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_instruments_status'))
        batch_op.drop_index(batch_op.f('ix_instruments_asset_type'))
        batch_op.drop_column('parent_instrument_id')
        batch_op.drop_column('provider_symbols')
        batch_op.drop_column('asset_type')
        batch_op.drop_column('status')

    with op.batch_alter_table('event_entities', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_event_entities_review_status'))
        batch_op.drop_index(batch_op.f('ix_event_entities_mapping_class'))
        batch_op.drop_column('review_status')
        batch_op.drop_column('evidence')
        batch_op.drop_column('mapping_class')

    with op.batch_alter_table('price_data_issues', schema=None) as batch_op:
        batch_op.drop_index('ix_price_issues_instrument_created')
        batch_op.drop_index(batch_op.f('ix_price_data_issues_issue_code'))

    op.drop_table('price_data_issues')
    with op.batch_alter_table('review_actions', schema=None) as batch_op:
        batch_op.drop_index('ix_review_actions_item')

    op.drop_table('review_actions')
