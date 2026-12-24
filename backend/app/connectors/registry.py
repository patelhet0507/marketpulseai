"""Connector registry: maps Source.connector keys to adapter classes."""

from __future__ import annotations

from typing import Any

from app.connectors.alpha_vantage import AlphaVantageConnector
from app.connectors.base import BaseConnector
from app.connectors.finnhub import FinnhubConnector
from app.connectors.gdelt import GDELTConnector
from app.connectors.india_exchanges import BSEConnector, NSEConnector
from app.connectors.industry import ClinicalTrialsConnector
from app.connectors.international import ExchangeDisclosureConnector, UnavailableConnector
from app.connectors.macro import FREDConnector, FrankfurterFXConnector
from app.connectors.rss import RSSConnector
from app.connectors.sec_edgar import SECEdgarConnector
from app.connectors.social import RedditConnector, XConnector
from app.core.config import Settings

CONNECTOR_CLASSES: dict[str, type[BaseConnector]] = {
    "gdelt": GDELTConnector,
    "rss": RSSConnector,
    "sec_edgar": SECEdgarConnector,
    "nse": NSEConnector,
    "bse": BSEConnector,
    "finnhub": FinnhubConnector,
    "alpha_vantage": AlphaVantageConnector,
    "fred": FREDConnector,
    "frankfurter": FrankfurterFXConnector,
    "x_api": XConnector,
    "reddit": RedditConnector,
    "clinicaltrials": ClinicalTrialsConnector,
    "exchange_disclosure": ExchangeDisclosureConnector,
    "unavailable": UnavailableConnector,
}


def build_connector(source: Any, settings: Settings) -> BaseConnector:
    connector_key = getattr(source, "connector", None) or "unavailable"
    connector_cls = CONNECTOR_CLASSES.get(connector_key, UnavailableConnector)
    return connector_cls(source, settings)


def connector_catalog() -> list[dict[str, Any]]:
    catalog = []
    for key, cls in sorted(CONNECTOR_CLASSES.items()):
        catalog.append(
            {
                "key": key,
                "display_name": cls.display_name,
                "capabilities": cls.capabilities.as_dict(),
                "default_reliability": cls.default_reliability,
            }
        )
    return catalog
