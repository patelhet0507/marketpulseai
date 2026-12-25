from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.connectors.prices import get_price_provider
from app.core.config import Settings
from app.services.angelone import (
    AngelOneClient,
    AngelOneInstrumentMaster,
    _parse_candle_ts,
    _redact,
    normalize_interval,
    parse_ws_binary,
)
from app.services.market_data import angelone_symbol_for, provider_symbol_for


def test_angelone_provider_registered():
    provider = get_price_provider("angelone")
    assert provider.key == "angelone"
    assert "NSE" in provider.capabilities.supported_exchanges
    assert provider.capabilities.realtime is True


def test_normalize_interval():
    assert normalize_interval("1d") == "ONE_DAY"
    assert normalize_interval("1m") == "ONE_MINUTE"
    assert normalize_interval("5m") == "FIVE_MINUTE"
    with pytest.raises(Exception):
        normalize_interval("2h")


def test_parse_candle_ts_ist_string():
    ts = _parse_candle_ts("2024-01-02 09:15:00")
    assert ts is not None
    assert ts.tzinfo is not None
    # IST 09:15 -> UTC 03:45
    assert ts.astimezone(timezone.utc).hour == 3
    assert ts.astimezone(timezone.utc).minute == 45


def test_redact_secrets():
    redacted = _redact({"api_key": "secret", "Authorization": "Bearer abc", "nested": {"totp": "123456", "ok": 1}})
    assert redacted["api_key"] == "***redacted***"
    assert redacted["Authorization"] == "***redacted***"
    assert redacted["nested"]["totp"] == "***redacted***"
    assert redacted["nested"]["ok"] == 1


def test_parse_ws_binary_ltp_packet():
    # mode=1, exch=1, token '2885' padded to 25, seq, exch_ts_ms, ltp_paise
    import struct

    token = b"2885".ljust(25, b"\x00")
    packet = struct.pack("<B", 1) + struct.pack("<B", 1) + token
    packet += struct.pack("<q", 42)  # seq
    packet += struct.pack("<q", 1710000000000)  # ms
    packet += struct.pack("<q", 2505050)  # paise
    out = parse_ws_binary(packet)
    assert out["subscription_mode_name"] == "LTP"
    assert out["token"] == "2885"
    assert out["last_traded_price"] == 25050.50
    assert out["exchange_type"] == 1


def test_parse_ws_binary_quote_packet():
    import struct

    token = b"2885".ljust(25, b"\x00")
    packet = struct.pack("<B", 2) + struct.pack("<B", 1) + token
    packet += struct.pack("<q", 1)  # seq
    packet += struct.pack("<q", 1710000000000)  # ts
    # ltp, ltq, atp, vol, buyqty(double), sellqty(double), open, high, low, close
    vals = [2505050, 10, 2500000, 12345]
    for v in vals:
        packet += struct.pack("<q", v)
    packet += struct.pack("<d", 100.0)
    packet += struct.pack("<d", 200.0)
    for v in [2400000, 2600000, 2300000, 2450000]:
        packet += struct.pack("<q", v)
    out = parse_ws_binary(packet)
    assert out["subscription_mode_name"] == "QUOTE"
    assert out["open_price_of_the_day"] == 24000.0
    assert out["high_price_of_the_day"] == 26000.0
    assert out["closed_price"] == 24500.0
    assert out["total_buy_quantity"] == 100.0


def test_instrument_master_resolve_prefers_equity():
    master = AngelOneInstrumentMaster()
    master._by_exchange_symbol = {
        ("NSE", "RELIANCE-EQ"): type("T", (), {"token": "2885", "symbol": "RELIANCE-EQ", "name": "Reliance", "exchange": "NSE", "exch_seg": "NSE", "instrumenttype": "", "lot_size": None})(),
        ("NSE", "RELIANCE-BE"): type("T", (), {"token": "9999", "symbol": "RELIANCE-BE", "name": "Reliance", "exchange": "NSE", "exch_seg": "NSE", "instrumenttype": "", "lot_size": None})(),
    }
    master._by_token = {("NSE", "2885"): master._by_exchange_symbol[("NSE", "RELIANCE-EQ")]}
    resolved = master.resolve(exchange="NSE", ticker="RELIANCE", provider_symbols={})
    assert resolved is not None
    assert resolved.token == "2885"
    assert resolved.symbol == "RELIANCE-EQ"


def test_angelone_symbol_for_from_provider_symbols():
    class I:
        ticker = "RELIANCE"
        provider_symbols = {"angelone": {"token": "2885", "symbol": "RELIANCE-EQ"}}
        meta = {}

    assert angelone_symbol_for(I(), "NSE") == "angelone:NSE:2885:RELIANCE-EQ"
    assert provider_symbol_for(I(), "NSE", "angelone") == "angelone:NSE:2885:RELIANCE-EQ"
    assert provider_symbol_for(I(), "NSE", "yahoo") == "RELIANCE.NS"


@pytest.mark.asyncio
async def test_angelone_client_login_and_candle_fetch_mocked(monkeypatch):
    settings = Settings(
        angelone_api_key="k",
        angelone_client_code="C1",
        angelone_pin="1234",
        angelone_totp_secret="JBSWY3DPEHPK3PXP",
        auth_secret_key="test-secret",
    )
    client = AngelOneClient(settings)

    async def fake_post(path, payload, auth=True):
        if path.endswith("loginByPassword"):
            return {"status": True, "data": {"jwtToken": "jwt", "refreshToken": "r", "feedToken": "f"}}
        if path.endswith("getCandleData"):
            return {"status": True, "data": [["2024-01-02 09:15:00", 100, 110, 90, 105, 1000]]}
        raise AssertionError(path)

    monkeypatch.setattr(client, "_post", fake_post)
    monkeypatch.setattr("app.services.angelone._totp", lambda secret: "123456")
    session = await client.login()
    assert session.jwt_token == "jwt"
    candles = await client.get_candles(exchange="NSE", symboltoken="2885", interval="ONE_DAY", from_dt=datetime(2024,1,1,tzinfo=timezone.utc), to_dt=datetime(2024,1,3,tzinfo=timezone.utc))
    assert len(candles) == 1
    assert candles[0]["close"] == 105.0
    assert candles[0]["timestamp"].tzinfo is not None
