"""Macroeconomic connectors: FRED (key required) and Frankfurter FX (free)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.connectors.base import (
    BaseConnector,
    NormalizedDocument,
    ProviderCapabilities,
    clean_text,
    truncate,
)
from app.core.errors import ConnectorUnavailable

FRED_OBSERVATIONS = "https://api.stlouisfed.org/fred/series/observations"
FRANKFURTER_LATEST = "https://api.frankfurter.app/latest"


class FREDConnector(BaseConnector):
    key = "fred"
    display_name = "FRED macroeconomic series"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=True,
        requires_auth=True,
        notes="Official macroeconomic series; release cadence depends on the series.",
    )
    default_reliability = "A"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        api_key = self.settings.fred_api_key
        if not api_key:
            raise ConnectorUnavailable("FRED_API_KEY is not configured")
        series_ids = self.config.get("series_ids") or ["CPIAUCSL"]
        docs: list[NormalizedDocument] = []
        for series_id in series_ids[:10]:
            params = {
                "series_id": series_id,
                "api_key": api_key,
                "file_type": "json",
                "sort_order": "desc",
                "limit": str(min(max(limit // len(series_ids), 1), 10)),
            }
            response = await self._http_get(FRED_OBSERVATIONS, params=params, provider="FRED")
            payload = self._parse_json(response, "FRED")
            observations = payload.get("observations", []) if isinstance(payload, dict) else []
            self.records_received += len(observations)
            for obs in observations:
                if obs.get("value") in (None, "."):
                    continue
                doc = self.normalize({"series_id": series_id, **obs})
                if since and doc.published_at < since:
                    continue
                if self.validate(doc):
                    self.records_rejected += 1
                    continue
                docs.append(doc)
        self._mark_success()
        return self.deduplicate(docs)

    def normalize(self, raw: dict[str, Any]) -> NormalizedDocument:
        series_id = raw.get("series_id", "UNKNOWN")
        date_str = str(raw.get("date", ""))
        published = datetime.now(timezone.utc)
        if date_str:
            try:
                published = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        value = raw.get("value")
        return NormalizedDocument(
            external_id=f"{series_id}:{date_str}:{value}"[:255],
            url=f"https://fred.stlouisfed.org/series/{series_id}",
            title=f"FRED {series_id} observation: {value} ({date_str})",
            summary=truncate(f"Macroeconomic series {series_id} reported {value} for {date_str}.", 300),
            published_at=published,
            published_at_original=date_str or None,
            original_timezone="UTC",
            payload={"series_id": series_id, "value": value, "connector": self.key},
        )


class FrankfurterFXConnector(BaseConnector):
    key = "frankfurter"
    display_name = "Frankfurter FX rates"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=True,
        notes="ECB reference rates; daily, not real-time.",
    )
    default_reliability = "A"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        base = self.config.get("base", "USD")
        symbols = self.config.get("symbols", ["INR", "EUR", "GBP", "JPY"])
        response = await self._http_get(
            FRANKFURTER_LATEST,
            params={"from": base, "to": ",".join(symbols)},
            provider="Frankfurter",
        )
        payload = self._parse_json(response, "Frankfurter")
        self.records_received = 1
        self._mark_success()
        return [self.normalize({"base": base, **payload})]

    def normalize(self, raw: dict[str, Any]) -> NormalizedDocument:
        date_str = str(raw.get("date") or "")
        published = datetime.now(timezone.utc)
        if date_str:
            try:
                published = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        base = raw.get("base", "USD")
        rates = raw.get("rates", {}) or {}
        pairs = ", ".join(f"{base}/{k}={v}" for k, v in sorted(rates.items()))
        return NormalizedDocument(
            external_id=f"fx:{base}:{date_str}"[:255],
            url="https://www.frankfurter.app/",
            title=f"ECB reference FX rates {date_str}: {pairs}",
            summary=truncate(clean_text(f"Daily reference rates for {base}: {pairs}") or "FX rates", 500),
            published_at=published,
            published_at_original=date_str or None,
            original_timezone="UTC",
            payload={"base": base, "rates": rates, "connector": self.key},
        )
