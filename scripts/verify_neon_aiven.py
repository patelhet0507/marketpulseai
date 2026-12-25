"""Temporary read-only verification script: Neon vs Aiven table/row/schema comparison.

SECURITY:
- Reads NEON_DATABASE_URL and AIVEN_DATABASE_URL from environment only.
- Never prints credentials, connection strings, or user records.
- Read-only: uses SELECT-only queries inside read-only transactions.
- No INSERT/UPDATE/DELETE/TRUNCATE/CREATE/ALTER/DROP/migrations/seed.
- Does not modify either database.

USAGE:
    set NEON_DATABASE_URL=...   (PowerShell)
    set AIVEN_DATABASE_URL=...
    python scripts/verify_neon_aiven.py

    Or on Unix:
    export NEON_DATABASE_URL=...
    export AIVEN_DATABASE_URL=...
    python scripts/verify_neon_aiven.py

The script connects independently to both databases, discovers all application
tables in the public schema, runs exact COUNT(*) on each, and compares schemas
(columns, types, indexes, constraints, foreign keys, sequences).

Output:
- Terminal report (PASS / FAIL)
- Written report: docs/NEON_AIVEN_VERIFICATION.md (not committed)
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import create_engine, text, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool

REPORT_PATH = "docs/NEON_AIVEN_VERIFICATION.md"


def mask_url(url: str | None) -> str:
    """Return a URL with credentials masked for safe logging."""
    if not url:
        return "<not set>"
    # Mask everything between :// and @
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        if "@" in rest:
            creds, hostpart = rest.split("@", 1)
            return f"{scheme}://{creds.split(':')[0]}:***@{hostpart}"
    return url


def connect_readonly(url: str) -> Engine:
    """Create a read-only SQLAlchemy engine to a PostgreSQL database."""
    # sslmode=require for managed providers (Neon/Aiven)
    sep = "&" if "?" in url else "?"
    url = f"{url}{sep}sslmode=require&connect_timeout=10"
    engine = create_engine(url, poolclass=NullPool, future=True)
    return engine


def discover_tables(engine: Engine) -> list[str]:
    """Return sorted list of application table names in public schema."""
    inspector = inspect(engine)
    # Exclude Alembic version table? No — include it, it matters for migration parity.
    tables = inspector.get_table_names(schema="public")
    return sorted(tables)


def row_count(engine: Engine, table: str) -> int | None:
    """Exact COUNT(*) for a table, read-only transaction."""
    with engine.connect() as conn:
        # Set transaction read-only for the session
        conn.execute(text("SET TRANSACTION READ ONLY"))
        result = conn.execute(text(f'SELECT count(*) FROM "public"."{table}"'))
        return int(result.scalar())


def get_columns(engine: Engine, table: str) -> list[dict[str, Any]]:
    inspector = inspect(engine)
    cols = inspector.get_columns(table, schema="public")
    # Normalize for comparison
    out = []
    for c in cols:
        out.append({
            "name": c["name"],
            "type": str(c["type"]),
            "nullable": bool(c.get("nullable", True)),
            "default": str(c.get("default")) if c.get("default") is not None else None,
        })
    return sorted(out, key=lambda x: x["name"])


def get_indexes(engine: Engine, table: str) -> list[dict[str, Any]]:
    inspector = inspect(engine)
    idxs = inspector.get_indexes(table, schema="public")
    out = []
    for ix in idxs:
        out.append({
            "name": ix.get("name"),
            "column_names": sorted(ix.get("column_names", [])),
            "unique": bool(ix.get("unique", False)),
        })
    return sorted(out, key=lambda x: (x["name"], x["column_names"]))


def get_constraints(engine: Engine, table: str) -> list[dict[str, Any]]:
    inspector = inspect(engine)
    cons = inspector.get_check_constraints(table, schema="public")
    out = []
    for c in cons:
        out.append({
            "name": c.get("name"),
            "sqltext": str(c.get("sqltext")),
        })
    return sorted(out, key=lambda x: x["name"] or "")


def get_foreign_keys(engine: Engine, table: str) -> list[dict[str, Any]]:
    inspector = inspect(engine)
    fks = inspector.get_foreign_keys(table, schema="public")
    out = []
    for fk in fks:
        out.append({
            "name": fk.get("name"),
            "constrained_columns": sorted(fk.get("constrained_columns", [])),
            "referred_table": fk.get("referred_table"),
            "referred_columns": sorted(fk.get("referred_columns", [])),
            "ondelete": fk.get("ondelete"),
        })
    return sorted(out, key=lambda x: x["name"] or "")


def get_sequences(engine: Engine) -> list[dict[str, Any]]:
    """List sequences in public schema with current last_value."""
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = conn.execute(
            text("""
                SELECT sequence_name
                FROM information_schema.sequences
                WHERE sequence_schema = 'public'
                ORDER BY sequence_name
            """)
        ).all()
    out = []
    for (seq_name,) in rows:
        try:
            with engine.connect() as conn2:
                conn2.execute(text("SET TRANSACTION READ ONLY"))
                cur = conn2.execute(text(f'SELECT last_value FROM "public"."{seq_name}"'))
                last_val = int(cur.scalar())
        except Exception as exc:  # pragma: no cover - defensive
            last_val = f"<error: {type(exc).__name__}>"
        out.append({"name": seq_name, "last_value": last_val})
    return out


def compare(left: Any, right: Any, label: str) -> tuple[bool, str]:
    if left == right:
        return True, f"  OK: {label} match"
    return False, f"  MISMATCH: {label}\n    left:  {left}\n    right: {right}"


def main() -> int:
    neon_url = os.environ.get("NEON_DATABASE_URL")
    aiven_url = os.environ.get("AIVEN_DATABASE_URL")

    report_lines: list[str] = []
    def w(line: str = "") -> None:
        report_lines.append(line)

    w("# MarketPulseAI — Neon vs Aiven Database Verification Report")
    w(f"Generated: {datetime.now(timezone.utc).isoformat()} UTC")
    w(f"Source (Neon): {mask_url(neon_url)}")
    w(f"Target (Aiven): {mask_url(aiven_url)}")
    w("Mode: read-only, SELECT-only, no schema/data modification")
    w("")

    if not neon_url or not aiven_url:
        w("## RESULT: SKIPPED")
        w("")
        w("NEON_DATABASE_URL and/or AIVEN_DATABASE_URL environment variables are not set.")
        w("Set them securely on your local machine (never paste into chat or commit), then re-run:")
        w("  set NEON_DATABASE_URL=...")
        w("  set AIVEN_DATABASE_URL=...")
        w("  python scripts/verify_neon_aiven.py")
        w("")
        w("This script does not modify any database and does not require network access")
        w("beyond the two PostgreSQL endpoints you configure.")
        path = REPORT_PATH
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(report_lines))
        print("\n".join(report_lines))
        print(f"\nReport written to {path}")
        return 0

    overall_pass = True

    try:
        neon = connect_readonly(neon_url)
        aiven = connect_readonly(aiven_url)
    except Exception as exc:
        w("## RESULT: FAIL (connection)")
        w(f"Could not create engines: {type(exc).__name__}")
        path = REPORT_PATH
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(report_lines))
        print("\n".join(report_lines))
        print(f"\nReport written to {path}")
        return 1

    # Test connectivity (read-only)
    for name, eng in (("Neon", neon), ("Aiven", aiven)):
        try:
            with eng.connect() as conn:
                conn.execute(text("SET TRANSACTION READ ONLY"))
                conn.execute(text("SELECT 1"))
            w(f"{name}: connection OK (read-only)")
        except Exception as exc:
            overall_pass = False
            w(f"{name}: connection FAILED — {type(exc).__name__}")
            path = REPORT_PATH
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(report_lines))
            print("\n".join(report_lines))
            print(f"\nReport written to {path}")
            return 1

    w("")
    w("## Table discovery (public schema)")
    neon_tables = discover_tables(neon)
    aiven_tables = discover_tables(aiven)
    w(f"Neon tables: {len(neon_tables)}")
    w(f"Aiven tables: {len(aiven_tables)}")

    neon_set = set(neon_tables)
    aiven_set = set(aiven_tables)
    only_neon = sorted(neon_set - aiven_set)
    only_aiven = sorted(aiven_set - neon_set)
    common = sorted(neon_set & aiven_set)

    if only_neon:
        overall_pass = False
        w(f"  Tables only in Neon ({len(only_neon)}): {only_neon}")
    if only_aiven:
        overall_pass = False
        w(f"  Tables only in Aiven ({len(only_aiven)}): {only_aiven}")
    if not only_neon and not only_aiven:
        w("  Table sets match.")

    w("")
    w("## Exact row counts (COUNT(*))")
    w(f"{'Table':45} {'Neon':>12} {'Aiven':>12} {'Match'}")
    w("-" * 80)
    row_mismatches: list[tuple[str, int, int]] = []
    for table in common:
        try:
            n_count = row_count(neon, table)
        except Exception as exc:
            overall_pass = False
            n_count = f"<error {type(exc).__name__}>"
        try:
            a_count = row_count(aiven, table)
        except Exception as exc:
            overall_pass = False
            a_count = f"<error {type(exc).__name__}>"

        match = (n_count == a_count) and not (isinstance(n_count, str) or isinstance(a_count, str))
        if not match:
            overall_pass = False
            row_mismatches.append((table, n_count, a_count))
        w(f"{table:45} {str(n_count):>12} {str(a_count):>12} {'PASS' if match else 'FAIL'}")

    w("")
    w(f"Tables compared: {len(common)}")
    w(f"Row-count mismatches: {len(row_mismatches)}")
    if row_mismatches:
        w("  Mismatched tables:")
        for t, n, a in row_mismatches:
            w(f"    {t}: Neon={n}, Aiven={a}")

    w("")
    w("## Column comparison (name, type, nullable, default)")
    col_mismatches: list[tuple[str, str, str, str]] = []
    for table in common:
        nc = get_columns(neon, table)
        ac = get_columns(aiven, table)
        if nc != ac:
            overall_pass = False
            col_mismatches.append(table)
            w(f"  {table}: column definition mismatch")
            # Detail per column
            nmap = {c["name"]: c for c in nc}
            amap = {c["name"]: c for c in ac}
            all_names = sorted(set(nmap) | set(amap))
            for cn in all_names:
                l = nmap.get(cn)
                r = amap.get(cn)
                if l is None:
                    w(f"    column '{cn}' missing in Neon")
                elif r is None:
                    w(f"    column '{cn}' missing in Aiven")
                elif l != r:
                    w(f"    column '{cn}': Neon={l}, Aiven={r}")
    if not col_mismatches:
        w("  All column definitions match across common tables.")

    w("")
    w("## Index comparison (name, columns, unique)")
    idx_mismatches: list[str] = []
    for table in common:
        ni = get_indexes(neon, table)
        ai = get_indexes(aiven, table)
        if ni != ai:
            overall_pass = False
            idx_mismatches.append(table)
            w(f"  {table}: index definition mismatch")
    if not idx_mismatches:
        w("  All index definitions match across common tables.")

    w("")
    w("## Constraint comparison (check constraints)")
    cons_mismatches: list[str] = []
    for table in common:
        nc = get_constraints(neon, table)
        ac = get_constraints(aiven, table)
        if nc != ac:
            overall_pass = False
            cons_mismatches.append(table)
            w(f"  {table}: check-constraint mismatch")
    if not cons_mismatches:
        w("  All check-constraint definitions match across common tables.")

    w("")
    w("## Foreign-key comparison")
    fk_mismatches: list[str] = []
    for table in common:
        nf = get_foreign_keys(neon, table)
        af = get_foreign_keys(aiven, table)
        if nf != af:
            overall_pass = False
            fk_mismatches.append(table)
            w(f"  {table}: foreign-key mismatch")
    if not fk_mismatches:
        w("  All foreign-key definitions match across common tables.")

    w("")
    w("## Sequence comparison (public schema)")
    nseqs = {s["name"]: s["last_value"] for s in get_sequences(neon)}
    aseqs = {s["name"]: s["last_value"] for s in get_sequences(aiven)}
    nseq_names = set(nseqs)
    aseq_names = set(aseq)
    only_n_seq = sorted(nseq_names - aseq_names)
    only_a_seq = sorted(aseq_names - nseq_names)
    seq_mismatch_vals = [k for k in sorted(nseq_names & aseq_names) if nseqs[k] != aseqs[k]]

    w(f"Neon sequences: {len(nseq_names)}")
    w(f"Aiven sequences: {len(aseq_names)}")
    if only_n_seq:
        overall_pass = False
        w(f"  Sequences only in Neon: {only_n_seq}")
    if only_a_seq:
        overall_pass = False
        w(f"  Sequences only in Aiven: {only_a_seq}")
    if seq_mismatch_vals:
        overall_pass = False
        w(f"  Sequence last_value mismatches ({len(seq_mismatch_vals)}):")
        for k in seq_mismatch_vals:
            w(f"    {k}: Neon={nseqs[k]}, Aiven={aseq[k]}")
    if not only_n_seq and not only_a_seq and not seq_mismatch_vals:
        w("  All sequences match.")

    w("")
    w("## Unexpected objects check")
    # Tables in Aiven not expected by app model set = only_aiven already reported.
    # No additional objects (views, materialized views) are compared here by design
    # to keep the script read-only and focused on application tables.
    w("  Only application tables in public schema are compared.")
    w("  Extra objects on either side are reported above as 'only in Neon' / 'only in Aiven'.")

    w("")
    w("## Overall result")
    if overall_pass and not only_neon and not only_aiven and not row_mismatches and not col_mismatches and not idx_mismatches and not cons_mismatches and not fk_mismatches and not only_n_seq and not only_a_seq and not seq_mismatch_vals:
        w("RESULT: PASS — Neon and Aiven schemas and row counts match for all common tables.")
    else:
        overall_pass = False
        w("RESULT: FAIL — differences detected (see sections above).")

    path = REPORT_PATH
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(report_lines))

    print("\n".join(report_lines))
    print(f"\nReport written to {path}")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    sys.exit(main())
