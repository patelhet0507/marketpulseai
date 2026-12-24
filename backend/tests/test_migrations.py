"""Verify the Alembic migration creates the full schema from scratch."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]

REQUIRED_TABLES = {
    "exchanges", "instruments", "instrument_listings", "sources", "source_runs",
    "raw_documents", "news_events", "event_entities", "event_relationships",
    "price_bars", "market_calendars", "model_registry", "predictions",
    "prediction_outcomes", "watchlists", "watchlist_items", "notifications",
    "experiment_runs", "datasets", "ingestion_jobs", "user_settings", "audit_logs",
}


def test_alembic_upgrade_head_creates_schema(tmp_path):
    db_path = tmp_path / "migration-test.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    code = (
        "from alembic.config import Config; from alembic import command; "
        "command.upgrade(Config('alembic.ini'), 'head')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-2000:]

    with sqlite3.connect(db_path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = REQUIRED_TABLES - tables
    assert not missing, f"migration missing tables: {sorted(missing)}"
    assert "alembic_version" in tables
