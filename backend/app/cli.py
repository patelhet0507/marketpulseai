"""Command-line utilities.

Usage (from backend/):
    python -m app.cli seed --demo
    python -m app.cli create-token --name colab --scopes ml:read,ml:write
    python -m app.cli collect --source gdelt-global
    python -m app.cli evaluate
    python -m app.cli status
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.security import generate_token, hash_token
from app.db.session import SessionLocal


def _session_or_hint():
    db = SessionLocal()
    try:
        db.execute(select(1))
    except OperationalError as exc:
        print(
            f"Database connection/query failed: {exc.orig!r} "
            "Check DATABASE_URL and that 'alembic upgrade head' has been run.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return db


def cmd_seed(args: argparse.Namespace) -> None:
    from app.db.seed import seed_demo_data, seed_reference_data, seed_watchlist

    db = _session_or_hint()
    try:
        counts = seed_reference_data(db)
        seed_watchlist(db)
        print(f"Seeded: {counts}")
        if args.demo:
            demo = seed_demo_data(db, get_settings())
            print(f"Demo data: {demo} (all synthetic and flagged)")
    finally:
        db.close()


def cmd_create_token(args: argparse.Namespace) -> None:
    from app.models.user import ApiToken

    db = _session_or_hint()
    try:
        scopes = [s.strip() for s in args.scopes.split(",") if s.strip()]
        token = generate_token("mpx")
        expires_at = (
            datetime.now(timezone.utc) + timedelta(days=args.expires_days)
            if args.expires_days
            else None
        )
        row = ApiToken(
            name=args.name,
            token_hash=hash_token(token),
            scopes=scopes,
            expires_at=expires_at,
        )
        db.add(row)
        db.commit()
        print("Experiment token created. It will NOT be shown again:")
        print(token)
        print(f"scopes={scopes} expires_at={expires_at}")
    finally:
        db.close()


def cmd_collect(args: argparse.Namespace) -> None:
    from app.services.ingestion import IngestionService

    async def _run() -> None:
        db = _session_or_hint()
        try:
            job = await IngestionService(db, get_settings()).run_all(
                source_keys=args.source or None,
                since_hours=args.since_hours,
                max_documents_per_source=args.limit,
            )
            print(f"Ingestion job {job.id}: {job.status}")
            for summary in (job.stats or {}).get("sources", []):
                print(
                    f"  {summary['source']}: {summary['status']} "
                    f"found={summary['found']} ingested={summary['ingested']} "
                    f"duplicates={summary['duplicates']} errors={summary['errors']}"
                    + (f" ({summary['error']})" if summary.get("error") else "")
                )
        finally:
            db.close()

    asyncio.run(_run())


def cmd_evaluate(args: argparse.Namespace) -> None:
    from app.services.outcomes import OutcomeService

    db = _session_or_hint()
    try:
        result = OutcomeService(db, get_settings()).evaluate_pending(
            limit=args.limit, allow_synthetic=args.allow_synthetic
        )
        print(f"Evaluation: {result}")
    finally:
        db.close()


def cmd_fetch_prices(args: argparse.Namespace) -> None:
    from app.core.logging import sanitize_log_text
    from app.models.market import Exchange, Instrument
    from app.services.market_data import make_price_ingestion_service, provider_key_for

    settings = get_settings()
    if args.enable_yahoo:
        settings.enable_yahoo_prices = True
    if not (settings.angelone_configured or settings.enable_yahoo_prices or args.provider):
        print(
            "No price provider enabled. Configure ANGELONE_* credentials, set "
            "ENABLE_YAHOO_PRICES=true, pass --provider, or re-run with --enable-yahoo.",
            file=sys.stderr,
        )
        raise SystemExit(2)

    async def _run() -> None:
        db = _session_or_hint()
        try:
            query = select(Instrument).where(Instrument.is_active.is_(True))
            if args.ticker:
                query = query.where(Instrument.ticker.in_([t.upper() for t in args.ticker]))
            instruments = db.scalars(query.limit(args.limit)).all()
            if not instruments:
                print("No instruments matched.")
                return
            end = datetime.now(timezone.utc)
            # Default is an incremental refresh (bounded 1-day overlap). Passing
            # --days explicitly forces a fixed historical window.
            start = end - timedelta(days=args.days) if args.days is not None else None
            ok = failed = 0
            for instrument in instruments:
                exchange = db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
                exchange_code = exchange.code if exchange else ""
                key = provider_key_for(settings, exchange_code, args.provider, ticker=instrument.ticker)
                try:
                    service = make_price_ingestion_service(
                        db, settings, exchange_code=exchange_code,
                        requested_provider=args.provider, ticker=instrument.ticker,
                    )
                    stored = await service.fetch_and_store(instrument, start=start, end=end)
                    print(f"{instrument.ticker:14s} provider={key:10s} stored={stored}")
                    ok += 1
                except Exception as exc:
                    print(f"{instrument.ticker:14s} provider={key:10s} FAILED: {sanitize_log_text(exc)}")
                    db.rollback()
                    failed += 1
                if args.sleep:
                    await asyncio.sleep(args.sleep)
            print(f"done: {ok} instrument(s) ok, {failed} failed")
        finally:
            db.close()

    asyncio.run(_run())


def cmd_status(_: argparse.Namespace) -> None:
    from app.models.ai import ModelRegistry, Prediction, PredictionOutcome
    from app.models.events import NewsEvent
    from app.models.market import Instrument
    from app.models.sources import Source

    db = _session_or_hint()
    try:
        for label, model in (
            ("sources", Source),
            ("instruments", Instrument),
            ("events", NewsEvent),
            ("predictions", Prediction),
            ("outcomes", PredictionOutcome),
            ("models", ModelRegistry),
        ):
            count = db.scalar(select(func.count()).select_from(model))
            print(f"{label:14s} {count}")
        pending = db.scalar(
            select(func.count()).select_from(Prediction).where(Prediction.status != "EVALUATED")
        )
        print(f"{'pending evals':14s} {pending}")
    finally:
        db.close()


def cmd_promote_owner(args: argparse.Namespace) -> None:
    """Operator-only bootstrap: upgrade the existing account to platform owner.

    Idempotent and safe to re-run. Refuses to create accounts - if the
    email is not registered yet, register it in the app first, then re-run.
    """
    from app.services.auth import promote_platform_owner

    db = _session_or_hint()
    try:
        user = promote_platform_owner(db, args.email)
        if user is None:
            print(f"No existing account found for {args.email}; register it first, then re-run.", file=sys.stderr)
            raise SystemExit(2)
        db.commit()
        print(f"Platform owner ready: id={user.id} email={user.email} role={user.role} is_platform_owner={user.is_platform_owner}")
    finally:
        db.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="MarketPulse AI utilities")
    sub = parser.add_subparsers(dest="command", required=True)

    seed = sub.add_parser("seed", help="Seed reference data (and optional demo data)")
    seed.add_argument("--demo", action="store_true", help="Also create clearly-labelled synthetic demo data")
    seed.set_defaults(func=cmd_seed)

    token = sub.add_parser("create-token", help="Create a scoped experiment token (shown once)")
    token.add_argument("--name", required=True)
    token.add_argument("--scopes", default="ml:read,ml:write")
    token.add_argument("--expires-days", type=int, default=None)
    token.set_defaults(func=cmd_create_token)

    collect = sub.add_parser("collect", help="Run ingestion now")
    collect.add_argument("--source", action="append", help="Source key (repeatable); default all enabled")
    collect.add_argument("--since-hours", type=int, default=24)
    collect.add_argument("--limit", type=int, default=50)
    collect.set_defaults(func=cmd_collect)

    prices = sub.add_parser("fetch-prices", help="Fetch daily OHLCV from the configured price provider")
    prices.add_argument("--ticker", action="append", help="Ticker (repeatable); default all active instruments")
    prices.add_argument("--days", type=int, default=None, help="Explicit lookback days (default: incremental refresh from latest stored bar)")
    prices.add_argument("--limit", type=int, default=50)
    prices.add_argument("--sleep", type=float, default=0.5, help="Seconds between instruments (be polite)")
    prices.add_argument(
        "--enable-yahoo",
        action="store_true",
        help="Opt in to the unofficial Yahoo endpoint for this run",
    )
    prices.add_argument(
        "--provider",
        default=None,
        help="Force a specific price provider key (e.g. angelone, yahoo)",
    )
    prices.set_defaults(func=cmd_fetch_prices)

    evaluate = sub.add_parser("evaluate", help="Evaluate matured predictions")
    evaluate.add_argument("--allow-synthetic", action="store_true")
    evaluate.add_argument("--limit", type=int, default=100)
    evaluate.set_defaults(func=cmd_evaluate)

    status = sub.add_parser("status", help="Print database counts")
    status.set_defaults(func=cmd_status)

    promote = sub.add_parser(
        "promote-owner",
        help="Idempotently promote an EXISTING account to platform owner + SUPERADMIN (never creates a user)",
    )
    promote.add_argument("--email", default="patelhet.0507@gmail.com", help="Existing account email to promote")
    promote.set_defaults(func=cmd_promote_owner)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
