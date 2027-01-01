"""Angel One SmartAPI integration (Indian market data only, no trading).

Backend-only. Credentials/tokens are never logged or returned to the
frontend. This module provides:
- auth/session management (TOTP login, JWT/feed token refresh)
- instrument master download + symbol->token mapping (NSE/BSE equity)
- historical candle fetch (getCandleData)
- quote snapshot (getMarketData/ltpData)
- WebSocket V2 binary packet parsing and a reconnecting stream manager

Official refs (verified against SmartAPI docs / smartapi-python SDK):
- REST root: https://apiconnect.angelone.in
- WS: wss://smartapisocket.angelone.in/smart-stream
- Login: POST /rest/auth/angelbroking/user/v1/loginByPassword {clientcode,password,totp}
- Refresh: POST /rest/auth/angelbroking/jwt/v1/generateTokens {refreshToken}
- Candles: POST /rest/secure/angelbroking/historical/v1/getCandleData
- Quote: POST /rest/secure/angelbroking/market/v1/quote (mode FULL/OHLC/LTP)
- WS modes: 1=LTP 2=QUOTE 3=SNAP_QUOTE; exchangeType 1=NSE_CM 3=BSE_CM
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.core.config import Settings
from app.core.logging import sanitize_log_text

logger = logging.getLogger(__name__)

ROOT_URL = "https://apiconnect.angelone.in"
WS_URL = "wss://smartapisocket.angelone.in/smart-stream"
INSTRUMENT_MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"

# SDK/SmartAPI interval names.
INTERVAL_MAP = {
    "1m": "ONE_MINUTE",
    "1min": "ONE_MINUTE",
    "3m": "THREE_MINUTE",
    "5m": "FIVE_MINUTE",
    "10m": "TEN_MINUTE",
    "15m": "FIFTEEN_MINUTE",
    "30m": "THIRTY_MINUTE",
    "1h": "ONE_HOUR",
    "60m": "ONE_HOUR",
    "1d": "ONE_DAY",
    "day": "ONE_DAY",
}
MAX_CANDLE_DAYS = {
    "ONE_MINUTE": 30,
    "THREE_MINUTE": 60,
    "FIVE_MINUTE": 100,
    "TEN_MINUTE": 100,
    "FIFTEEN_MINUTE": 200,
    "THIRTY_MINUTE": 200,
    "ONE_HOUR": 400,
    "ONE_DAY": 2000,
}
EXCHANGE_TYPE = {"NSE": 1, "NFO": 2, "BSE": 3, "BFO": 4, "MCX": 5}
MODE_MAP = {"LTP": 1, "QUOTE": 2, "SNAP_QUOTE": 3, "FULL": 3}
MODE_NAME = {1: "LTP", 2: "QUOTE", 3: "SNAP_QUOTE"}
MAX_WS_SUBSCRIPTIONS = 1000  # SmartAPI per-Client-ID subscription quota
MAX_WS_CONNECTIONS = 3       # SmartAPI concurrent WebSocket connections per Client ID


class AngelOneError(RuntimeError):
    pass


class AngelOneAuthError(AngelOneError):
    pass


class AngelOneRateLimitError(AngelOneError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _mask(value: str | None, keep: int = 4) -> str:
    if not value:
        return ""
    return ("*" * max(0, len(value) - keep)) + value[-keep:]


def _totp(secret: str) -> str:
    try:
        import pyotp

        return pyotp.TOTP(secret).now()
    except Exception as exc:  # pragma: no cover - depends on optional dep
        raise AngelOneAuthError("TOTP generation failed (install pyotp and verify ANGELONE_TOTP_SECRET)") from exc


def _redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if any(s in lk for s in ("token", "password", "secret", "totp", "pin", "authorization", "apikey", "api_key")):
                out[k] = "***redacted***"
            else:
                out[k] = _redact(v)
        return out
    if isinstance(obj, list):
        return [_redact(v) for v in obj]
    return obj


@dataclass
class AngelOneSession:
    jwt_token: str
    refresh_token: str
    feed_token: str
    client_code: str
    created_at: datetime = field(default_factory=_now)
    refreshed_at: datetime = field(default_factory=_now)

    @property
    def auth_header(self) -> str:
        token = self.jwt_token
        return token if token.lower().startswith("bearer ") else f"Bearer {token}"


class AngelOneClient:
    """Small REST client; no SDK dependency at runtime."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._session: AngelOneSession | None = None
        self._lock = asyncio.Lock()
        self.last_auth_error: str | None = None
        self.last_auth_at: datetime | None = None
        self.last_success_at: datetime | None = None

    @property
    def configured(self) -> bool:
        s = self.settings
        return bool(s.angelone_api_key and s.angelone_client_code and s.angelone_pin and s.angelone_totp_secret)

    def _headers(self, session: AngelOneSession | None = None) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": "127.0.0.1",
            "X-ClientPublicIP": "127.0.0.1",
            "X-MACAddress": "00:00:00:00:00:00",
            "X-PrivateKey": self.settings.angelone_api_key,
        }
        if session is not None:
            headers["Authorization"] = session.auth_header
        return headers

    async def _post(self, path: str, payload: dict[str, Any], *, auth: bool = True) -> dict[str, Any]:
        session = await self.ensure_session() if auth else None
        url = ROOT_URL + path
        max_attempts = 3  # bounded backoff on transient throttling / 5xx only
        async with httpx.AsyncClient(timeout=self.settings.http_timeout_seconds) as client:
            for attempt in range(max_attempts):
                resp = await client.post(url, json=payload, headers=self._headers(session))
                if resp.status_code in (429, 500, 502, 503, 504) and attempt + 1 < max_attempts:
                    delay = min(0.5 * (2 ** attempt), 2.0)
                    logger.warning(
                        "angelone.http.retry path=%s status=%s attempt=%s delay=%.2fs",
                        path, resp.status_code, attempt + 1, delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                break
        if resp.status_code == 429:
            raise AngelOneRateLimitError("Angel One rate limit reached")
        if resp.status_code >= 500:
            raise AngelOneError(f"Angel One upstream error ({resp.status_code})")
        try:
            data = resp.json()
        except Exception:
            resp.raise_for_status()
            raise AngelOneError(f"Non-JSON response from Angel One ({resp.status_code})")
        if not data.get("status", True) and resp.status_code >= 400:
            msg = str(data.get("message") or data.get("errorcode") or resp.status_code)
            raise AngelOneError(sanitize_log_text(msg)[:300])
        if data.get("status") is False:
            msg = str(data.get("message") or data.get("errorcode") or "request failed")
            # session expiry -> clear and signal auth error
            if "token" in msg.lower() or "jwt" in msg.lower() or "session" in msg.lower():
                self._session = None
                raise AngelOneAuthError(sanitize_log_text(msg)[:300])
            raise AngelOneError(sanitize_log_text(msg)[:300])
        self.last_success_at = _now()
        return data

    async def login(self) -> AngelOneSession:
        if not self.configured:
            raise AngelOneAuthError("Angel One credentials are not configured")
        payload = {
            "clientcode": self.settings.angelone_client_code,
            "password": self.settings.angelone_pin,
            "totp": _totp(self.settings.angelone_totp_secret),
        }
        try:
            data = await self._post("/rest/auth/angelbroking/user/v1/loginByPassword", payload, auth=False)
        except Exception as exc:
            self.last_auth_error = str(sanitize_log_text(exc))[:300]
            raise
        d = data.get("data") or {}
        jwt_token = d.get("jwtToken")
        refresh_token = d.get("refreshToken")
        feed_token = d.get("feedToken")
        if not (jwt_token and refresh_token and feed_token):
            self.last_auth_error = "Login response missing tokens"
            raise AngelOneAuthError("Angel One login response missing jwt/refresh/feed token")
        self._session = AngelOneSession(
            jwt_token=str(jwt_token),
            refresh_token=str(refresh_token),
            feed_token=str(feed_token),
            client_code=self.settings.angelone_client_code,
        )
        self.last_auth_at = _now()
        self.last_auth_error = None
        logger.info("angelone.auth.login_ok client=%s", sanitize_log_text(_mask(self.settings.angelone_client_code)))
        return self._session

    async def ensure_session(self) -> AngelOneSession:
        async with self._lock:
            if self._session is None:
                return await self.login()
            # proactive refresh
            age = (_now() - self._session.refreshed_at).total_seconds()
            if age > max(60, 3600 - self.settings.angelone_token_refresh_margin_seconds):
                try:
                    return await self.refresh()
                except Exception:
                    return await self.login()
            return self._session

    async def refresh(self) -> AngelOneSession:
        if self._session is None:
            return await self.login()
        payload = {"refreshToken": self._session.refresh_token}
        data = await self._post("/rest/auth/angelbroking/jwt/v1/generateTokens", payload, auth=False)
        d = data.get("data") or {}
        jwt_token = d.get("jwtToken") or self._session.jwt_token
        feed_token = d.get("feedToken") or self._session.feed_token
        refresh_token = d.get("refreshToken") or self._session.refresh_token
        self._session.jwt_token = str(jwt_token)
        self._session.feed_token = str(feed_token)
        self._session.refresh_token = str(refresh_token)
        self._session.refreshed_at = _now()
        self.last_auth_at = _now()
        self.last_auth_error = None
        return self._session

    async def logout(self) -> None:
        if self._session is None:
            return
        try:
            await self._post("/rest/secure/angelbroking/user/v1/logout", {"clientcode": self.settings.angelone_client_code}, auth=True)
        finally:
            self._session = None

    async def get_candles(self, *, exchange: str, symboltoken: str, interval: str, from_dt: datetime, to_dt: datetime) -> list[dict[str, Any]]:
        payload = {
            "exchange": exchange,
            "symboltoken": str(symboltoken),
            "interval": interval,
            "fromdate": from_dt.strftime("%Y-%m-%d %H:%M"),
            "todate": to_dt.strftime("%Y-%m-%d %H:%M"),
        }
        data = await self._post("/rest/secure/angelbroking/historical/v1/getCandleData", payload, auth=True)
        rows = data.get("data") or []
        out = []
        for row in rows:
            # [timestamp, open, high, low, close, volume]
            if not isinstance(row, list) or len(row) < 6:
                continue
            ts = _parse_candle_ts(row[0])
            if ts is None:
                continue
            out.append({
                "timestamp": ts,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]) if row[5] is not None else None,
            })
        return out

    async def get_quote(
        self, *, exchange: str, symboltoken: str, tradingsymbol: str,
        mode: str = "FULL", symboltokens: list[str] | None = None,
    ) -> dict[str, Any]:
        tokens = [str(t) for t in (symboltokens if symboltokens is not None else [symboltoken]) if str(t)]
        payload = {"mode": mode, "exchangeTokens": {exchange: tokens[:50]}}
        data = await self._post("/rest/secure/angelbroking/market/v1/quote", payload, auth=True)
        fetched = ((data.get("data") or {}).get("fetched") or [])
        return {"data": {"fetched": fetched}} if symboltokens is not None else (fetched[0] if fetched else {})

    async def get_ltp(self, *, exchange: str, tradingsymbol: str, symboltoken: str) -> dict[str, Any]:
        payload = {"exchange": exchange, "tradingsymbol": tradingsymbol, "symboltoken": str(symboltoken)}
        data = await self._post("/rest/secure/angelbroking/order/v1/getLtpData", payload, auth=True)
        return data.get("data") or {}

    def status(self) -> dict[str, Any]:
        s = self._session
        return {
            "configured": self.configured,
            "authenticated": s is not None,
            "client_code_masked": _mask(self.settings.angelone_client_code),
            "last_auth_at": self.last_auth_at.isoformat() if self.last_auth_at else None,
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "last_auth_error": self.last_auth_error,
            "session_age_seconds": int((_now() - s.refreshed_at).total_seconds()) if s else None,
        }


def _parse_candle_ts(value: Any) -> datetime | None:
    if isinstance(value, (int, float)):
        # epoch ms or s
        v = float(value)
        if v > 10_000_000_000:
            v = v / 1000.0
        return datetime.fromtimestamp(v, tz=timezone.utc)
    if isinstance(value, str):
        s = value.strip()
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(s.replace("+05:30", "+0530"), fmt)
                if dt.tzinfo is None:
                    # Angel returns IST local times; treat as IST then convert to UTC
                    from zoneinfo import ZoneInfo
                    dt = dt.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
                return dt.astimezone(timezone.utc)
            except Exception:
                continue
        try:
            # handle ISO with colon tz
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                from zoneinfo import ZoneInfo
                dt = dt.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
            return dt.astimezone(timezone.utc)
        except Exception:
            return None
    return None


def normalize_interval(interval: str) -> str:
    key = (interval or "1d").strip()
    if key.upper() in MAX_CANDLE_DAYS:  # already a SmartAPI interval name (idempotent)
        return key.upper()
    key = key.lower()
    mapped = INTERVAL_MAP.get(key)
    if not mapped:
        raise AngelOneError(f"Unsupported Angel One interval: {interval}")
    return mapped


def interval_max_days(interval: str) -> int:
    return MAX_CANDLE_DAYS.get(normalize_interval(interval), 30)


# ---------------- instrument master / mapping ----------------

@dataclass
class InstrumentToken:
    token: str
    symbol: str
    name: str
    exchange: str
    exch_seg: str
    instrumenttype: str
    lot_size: str | None = None


class AngelOneInstrumentMaster:
    def __init__(self):
        self._loaded_at: datetime | None = None
        self._by_exchange_symbol: dict[tuple[str, str], InstrumentToken] = {}
        self._by_token: dict[tuple[str, str], InstrumentToken] = {}

    @property
    def loaded_at(self) -> datetime | None:
        return self._loaded_at

    def count(self) -> int:
        return len(self._by_token)

    async def refresh(self, *, force: bool = False) -> int:
        if not force and self._loaded_at and (_now() - self._loaded_at) < timedelta(hours=12) and self._by_token:
            return self.count()
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.get(INSTRUMENT_MASTER_URL)
            resp.raise_for_status()
            data = resp.json()
        mapping: dict[tuple[str, str], InstrumentToken] = {}
        by_token: dict[tuple[str, str], InstrumentToken] = {}
        for row in data:
            exch = str(row.get("exch_seg") or row.get("exchange") or "").upper()
            symbol = str(row.get("symbol") or row.get("tradingsymbol") or "").upper()
            token = str(row.get("token") or row.get("symboltoken") or "")
            name = str(row.get("name") or "")
            itype = str(row.get("instrumenttype") or "")
            if not exch or not symbol or not token:
                continue
            item = InstrumentToken(token=token, symbol=symbol, name=name, exchange=exch, exch_seg=exch, instrumenttype=itype, lot_size=row.get("lotsize"))
            by_token[(exch, token)] = item
            # prefer plain equity symbols (EQ/-EQ series) for NSE/BSE CM
            key = (exch, symbol)
            prev = mapping.get(key)
            if prev is None:
                mapping[key] = item
            else:
                # prefer non-derivative / EQ-like
                if _equity_score(item) > _equity_score(prev):
                    mapping[key] = item
        self._by_exchange_symbol = mapping
        self._by_token = by_token
        self._loaded_at = _now()
        logger.info("angelone.instrument_master.loaded count=%s", len(by_token))
        return len(by_token)

    def search(self, *, query: str, exchange: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        """Search cached equity rows from the public scrip master (no auth needed)."""
        needle = query.strip().upper()
        if not needle or self.count() == 0:
            return []
        ex_filter = exchange.upper() if exchange else None
        out: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for (exch, symbol), item in self._by_exchange_symbol.items():
            if ex_filter and exch != ex_filter:
                continue
            if exch not in {"NSE", "BSE"}:
                continue
            if needle not in symbol and needle not in item.name.upper():
                continue
            if item.instrumenttype and item.instrumenttype.upper() not in {"", "EQ"}:
                continue
            key = (exch, item.name or symbol)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "exchange": exch, "symbol": item.symbol, "name": item.name,
                "token": item.token, "ticker": symbol.split("-")[0],
            })
            if len(out) >= limit:
                break
        return out

    def resolve(self, *, exchange: str, ticker: str, provider_symbols: dict[str, Any] | None = None) -> InstrumentToken | None:
        provider_symbols = provider_symbols or {}
        angelone_cfg = provider_symbols.get("angelone") if isinstance(provider_symbols.get("angelone"), dict) else {}
        # explicit mapping wins (both flat provider_symbols.angelone_token and
        # nested provider_symbols.angelone.token are supported)
        explicit = provider_symbols.get("angelone_token") or angelone_cfg.get("token")
        explicit_symbol = (
            provider_symbols.get("angelone_symbol")
            or angelone_cfg.get("symbol")
            or provider_symbols.get("angelone_tradingsymbol")
        )
        exch = exchange.upper()
        if explicit:
            found = self._by_token.get((exch, str(explicit)))
            if found:
                return found
            # Stale explicit token: never silently send an unknown token to
            # SmartAPI; fall back to symbol resolution from the current master.
            logger.warning("angelone.resolve.stale_explicit_token exchange=%s ticker=%s", exch, ticker)
        sym = str(explicit_symbol or ticker).upper().strip()
        # NSE equities in Angel master commonly look like "RELIANCE-EQ"
        candidates = [sym]
        if exch in {"NSE", "BSE"} and not sym.endswith("-EQ") and not sym.startswith("^"):
            candidates.insert(0, f"{sym}-EQ")
        for cand in candidates:
            found = self._by_exchange_symbol.get((exch, cand))
            if found:
                return found
        # suffix-insensitive fallback
        for (ex, symbol), item in self._by_exchange_symbol.items():
            if ex == exch and (symbol == sym or symbol.startswith(sym + "-")):
                return item
        return None


def _equity_score(item: InstrumentToken) -> int:
    s = item.symbol.upper()
    it = (item.instrumenttype or "").upper()
    score = 0
    if s.endswith("-EQ"):
        score += 10
    if it in {"", "EQ"}:
        score += 5
    if "BE" in s:
        score -= 1
    return score


# ---------------- websocket v2 parsing / manager ----------------

def parse_ws_binary(binary_data: bytes) -> dict[str, Any]:
    """Parse SmartAPI WebSocket v2 binary tick (LTP/QUOTE/SNAP_QUOTE)."""
    if len(binary_data) < 51:
        return {"raw_len": len(binary_data)}
    mode = struct.unpack("<B", binary_data[0:1])[0]
    exchange_type = struct.unpack("<B", binary_data[1:2])[0]
    token = binary_data[2:27].split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
    seq = struct.unpack("<q", binary_data[27:35])[0]
    exch_ts_ms = struct.unpack("<q", binary_data[35:43])[0]
    ltp_paise = struct.unpack("<q", binary_data[43:51])[0]
    out: dict[str, Any] = {
        "subscription_mode": mode,
        "subscription_mode_name": MODE_NAME.get(mode, str(mode)),
        "exchange_type": exchange_type,
        "token": token,
        "sequence_number": seq,
        "exchange_timestamp": datetime.fromtimestamp(exch_ts_ms / 1000, tz=timezone.utc) if exch_ts_ms > 0 else None,
        "last_traded_price": ltp_paise / 100.0,
    }
    if mode in (2, 3) and len(binary_data) >= 123:
        out.update({
            "last_traded_quantity": struct.unpack("<q", binary_data[51:59])[0],
            "average_traded_price": struct.unpack("<q", binary_data[59:67])[0] / 100.0,
            "volume_trade_for_the_day": struct.unpack("<q", binary_data[67:75])[0],
            "total_buy_quantity": struct.unpack("<d", binary_data[75:83])[0],
            "total_sell_quantity": struct.unpack("<d", binary_data[83:91])[0],
            "open_price_of_the_day": struct.unpack("<q", binary_data[91:99])[0] / 100.0,
            "high_price_of_the_day": struct.unpack("<q", binary_data[99:107])[0] / 100.0,
            "low_price_of_the_day": struct.unpack("<q", binary_data[107:115])[0] / 100.0,
            "closed_price": struct.unpack("<q", binary_data[115:123])[0] / 100.0,
        })
    if mode == 3 and len(binary_data) >= 379:
        ltt = struct.unpack("<q", binary_data[123:131])[0]
        out.update({
            "last_traded_timestamp": datetime.fromtimestamp(ltt / 1000, tz=timezone.utc) if ltt > 0 else None,
            "open_interest": struct.unpack("<q", binary_data[131:139])[0],
            "open_interest_change_percentage": struct.unpack("<q", binary_data[139:147])[0],
        })
    return out


class AngelOneStreamManager:
    """In-process WS v2 manager (best-effort, single process).

    It maintains one authenticated connection, resubscribes on reconnect,
    and stores the latest normalized tick per (exchange_type, token).
    Persistence into PriceBar is handled by a caller (poll/flush) to keep
    DB session ownership explicit.
    """

    def __init__(self, settings: Settings, client: AngelOneClient):
        self.settings = settings
        self.client = client
        self._ws = None
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._subscriptions: dict[int, dict[int, set[str]]] = {}  # mode -> exchangeType -> tokens
        self._latest: dict[tuple[int, str], dict[str, Any]] = {}
        self.connected = False
        self.last_message_at: datetime | None = None
        self.last_error: str | None = None
        self.reconnect_count = 0

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.settings.angelone_stream_enabled,
            "configured": self.client.configured,
            "connected": self.connected,
            "last_message_at": self.last_message_at.isoformat() if self.last_message_at else None,
            "last_error": self.last_error,
            "reconnect_count": self.reconnect_count,
            "subscriptions": {MODE_NAME.get(m, str(m)): {str(ex): sorted(tokens) for ex, tokens in exmap.items()} for m, exmap in self._subscriptions.items()},
            "latest_ticks_cached": len(self._latest),
        }

    def latest_ticks(self) -> list[dict[str, Any]]:
        return list(self._latest.values())

    async def subscribe(self, *, mode: int, exchange_type: int, tokens: list[str]) -> None:
        if mode not in MODE_NAME:
            raise AngelOneError(f"Unsupported Angel One WS mode: {mode}")
        if exchange_type not in set(EXCHANGE_TYPE.values()):
            raise AngelOneError(f"Unsupported Angel One WS exchange type: {exchange_type}")
        bucket = self._subscriptions.setdefault(mode, {}).setdefault(exchange_type, set())
        total = sum(len(ex_tokens) for exmap in self._subscriptions.values() for ex_tokens in exmap.values())
        new_tokens: list[str] = []
        for raw in tokens:
            token = str(raw).strip()
            if not token or token in bucket:
                continue
            if total + len(new_tokens) >= MAX_WS_SUBSCRIPTIONS:
                logger.warning("angelone.ws.subscription_quota_reached limit=%s", MAX_WS_SUBSCRIPTIONS)
                break
            bucket.add(token)
            new_tokens.append(token)
        if new_tokens and self._ws is not None:
            await self._send_subscribe(mode, exchange_type, new_tokens)

    async def _send_subscribe(self, mode: int, exchange_type: int, tokens: list[str]) -> None:
        payload = {"correlationID": "mpulse0001", "action": 1, "params": {"mode": mode, "tokenList": [{"exchangeType": exchange_type, "tokens": [str(t) for t in tokens]}]}}
        await self._ws.send(json.dumps(payload))

    async def start(self) -> None:
        if not self.settings.angelone_stream_enabled or not self.client.configured:
            logger.info(
                "angelone.ws.start_skipped enabled=%s configured=%s",
                self.settings.angelone_stream_enabled, self.client.configured,
            )
            return
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="angelone-ws")

    async def stop(self) -> None:
        self._stop.set()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except Exception:
                pass

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                await self._connect_once()
                backoff = 1.0
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                self.last_error = str(sanitize_log_text(exc))[:300]
                self.reconnect_count += 1
                sleep_for = min(backoff, self.settings.angelone_ws_reconnect_max_seconds)
                jitter = 0.25 * sleep_for
                await asyncio.sleep(sleep_for + (jitter * (time.time() % 1)))
                backoff = min(sleep_for * 2, self.settings.angelone_ws_reconnect_max_seconds)

    async def _heartbeat_loop(self, ws, heartbeat_seconds: float) -> None:
        """SmartAPI WS v2 requires a text "ping" -> "pong" heartbeat."""
        while not self._stop.is_set():
            try:
                await asyncio.sleep(heartbeat_seconds)
                await ws.send("ping")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("angelone.ws.heartbeat_send_failed: %s", sanitize_log_text(exc)[:200])
                break

    async def _connect_once(self) -> None:
        try:
            import websockets
        except Exception as exc:  # pragma: no cover
            raise AngelOneError("websockets package is required for Angel One streaming") from exc
        session = await self.client.ensure_session()
        headers = {
            "Authorization": session.auth_header,
            "x-api-key": self.settings.angelone_api_key,
            "x-client-code": self.settings.angelone_client_code,
            "x-feed-token": session.feed_token,
        }
        heartbeat = max(5, min(30, int(self.settings.angelone_ws_heartbeat_seconds)))
        try:
            # Protocol-level pings are disabled: SmartAPI expects application-level
            # text ping/pong frames, handled by _heartbeat_loop below.
            async with websockets.connect(
                WS_URL, additional_headers=headers,
                ping_interval=None, ping_timeout=None,
                open_timeout=self.settings.http_timeout_seconds, max_size=2**20,
            ) as ws:
                self._ws = ws
                self.connected = True
                self.last_error = None
                logger.info("angelone.ws.connected")
                # resubscribe to the deduplicated subscription set
                for mode, exmap in self._subscriptions.items():
                    for ex_type, tokens in exmap.items():
                        if tokens:
                            await self._send_subscribe(mode, ex_type, sorted(tokens))
                last_pong = time.monotonic()
                heartbeat_task = asyncio.create_task(self._heartbeat_loop(ws, heartbeat), name="angelone-ws-heartbeat")
                try:
                    async for msg in ws:
                        if self._stop.is_set():
                            break
                        if isinstance(msg, (bytes, bytearray)):
                            tick = parse_ws_binary(bytes(msg))
                            token = str(tick.get("token") or "")
                            ex_type = int(tick.get("exchange_type") or 0)
                            if token:
                                tick["received_at"] = _now().isoformat()
                                tick["provider"] = "angelone"
                                tick["stale"] = False
                                self._latest[(ex_type, token)] = tick
                                self.last_message_at = _now()
                            last_pong = time.monotonic()
                        else:
                            text = str(msg).strip().lower()
                            if text == "ping":
                                await ws.send("pong")
                                last_pong = time.monotonic()
                                self.last_message_at = _now()
                            elif text == "pong":
                                last_pong = time.monotonic()
                                self.last_message_at = _now()
                        if time.monotonic() - last_pong > heartbeat * 3:
                            raise AngelOneError("SmartAPI WebSocket heartbeat timed out")
                finally:
                    heartbeat_task.cancel()
                    try:
                        await heartbeat_task
                    except (asyncio.CancelledError, Exception):
                        pass
                    self._ws = None
                    self.connected = False
        except Exception as exc:
            # 401/403 handshake means a stale feed token; invalidate the cached
            # session so the next reconnect performs a fresh login.
            response = getattr(exc, "response", None)
            status = getattr(response, "status_code", None)
            lowered = str(exc).lower()
            if status in (401, 403) or any(s in lowered for s in ("401", "403", "unauthorized", "forbidden")):
                self.client._session = None
                logger.warning("angelone.ws.auth_rejected; cached session invalidated for re-login")
            raise


# module-level singletons (per process)
_client_singleton: AngelOneClient | None = None
_master_singleton = AngelOneInstrumentMaster()
_stream_singleton: AngelOneStreamManager | None = None


def get_angelone_client(settings: Settings) -> AngelOneClient:
    global _client_singleton
    if _client_singleton is None:
        _client_singleton = AngelOneClient(settings)
    return _client_singleton


def get_angelone_master() -> AngelOneInstrumentMaster:
    return _master_singleton


async def resolve_or_refresh_master(
    *,
    exchange: str,
    ticker: str,
    provider_symbols: dict[str, Any] | None = None,
) -> InstrumentToken | None:
    """Resolve a symbol, refreshing the public scrip master on demand."""
    master = get_angelone_master()
    if master.count() == 0:
        await master.refresh(force=False)
    return master.resolve(exchange=exchange, ticker=ticker, provider_symbols=provider_symbols)


def get_angelone_stream(settings: Settings) -> AngelOneStreamManager:
    global _stream_singleton
    if _stream_singleton is None:
        _stream_singleton = AngelOneStreamManager(settings, get_angelone_client(settings))
    return _stream_singleton
