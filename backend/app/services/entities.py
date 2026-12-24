"""Company/ticker detection and event-entity mapping.

Design principles:
- A mention is not an impact. Mapping class, relevance, confidence and evidence
  are stored separately from sentiment and from observed market outcomes.
- Short tickers only match when uppercase in the original text.
- Longest alias wins; overlapping matches are discarded.
- Parent and subsidiary are distinct instruments. A parent is never silently
  substituted for a subsidiary (or vice versa); relationships are explicit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.market import Exchange, Instrument

# Common words that are also exchange tickers somewhere in the world.
TICKER_BLACKLIST = {
    "A", "I", "IT", "ON", "ALL", "NOW", "GO", "BE", "CAN", "FOR", "OR", "SO", "UP",
    "OUT", "KEY", "PM", "AM", "AN", "AS", "AT", "BY", "DO", "HE", "IF", "IN", "IS",
    "ME", "MY", "NO", "OF", "TO", "US", "WE", "AI", "CEO", "CFO", "IPO", "GDP",
}

ROLE_CUES: dict[str, tuple[str, ...]] = {
    "competitor": ("competitor", "rival", "peers"),
    "supplier": ("supplier", "vendor", "partner", "contract manufacturer"),
    "subsidiary": ("subsidiary", "arm of", "unit of", "wholly owned"),
}

MACRO_CATEGORIES = {
    "interest_rate_change", "inflation", "macro_release", "geopolitical",
    "commodity_shock", "tariffs", "institutional_investment",
}

RELIABILITY_FACTOR = {"A": 1.0, "B": 0.95, "C": 0.8, "D": 0.6}
_NAME_SUFFIXES = {
    "ltd", "limited", "inc", "incorporated", "corp", "corporation", "plc", "llc",
    "co", "company", "sa", "ag", "nv", "se", "group", "holdings",
}

_WINDOW = 140


def normalize_company_name(value: str | None) -> str:
    """Case/punctuation/suffix-normalized company name for comparisons."""
    words = re.findall(r"[a-z0-9]+", (value or "").lower())
    return " ".join(word for word in words if word not in _NAME_SUFFIXES)


@dataclass(frozen=True)
class InstrumentRef:
    id: str
    ticker: str
    name: str
    exchange: str
    aliases: tuple[str, ...] = ()
    sector: str | None = None
    country: str | None = None
    asset_type: str = "equity"
    is_benchmark: bool = False
    parent_instrument_id: str | None = None


@dataclass
class EntityMatch:
    instrument_id: str
    ticker: str
    exchange: str
    company_name: str
    role: str = "mentioned"
    relevance: float = 0.3
    sentiment: str = "neutral"
    confidence: float = 0.5
    matched_alias: str = ""
    mentions: int = 1
    mapping_class: str = "UNVERIFIED"
    evidence: dict = field(default_factory=dict)
    # matched = one instrument explains the surface form; ambiguous = the same
    # surface form belongs to several instruments, so no single link is stored
    # as fact (mapping stays UNVERIFIED and goes to human review).
    resolution_state: str = "matched"
    ambiguous_candidates: list[dict] = field(default_factory=list)


def build_universe(db: Session) -> list[InstrumentRef]:
    rows = db.execute(
        select(Instrument, Exchange.code)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .where(Instrument.is_active.is_(True))
    ).all()
    return [
        InstrumentRef(
            id=instrument.id,
            ticker=instrument.ticker,
            name=instrument.name,
            exchange=exchange_code,
            aliases=tuple(instrument.aliases or []),
            sector=instrument.sector,
            country=instrument.country,
            asset_type=instrument.asset_type or "equity",
            is_benchmark=bool((instrument.meta or {}).get("is_benchmark")),
            parent_instrument_id=instrument.parent_instrument_id,
        )
        for instrument, exchange_code in rows
    ]


def _alias_pattern(alias: str, *, ticker: bool) -> re.Pattern[str] | None:
    alias = alias.strip()
    if not alias:
        return None
    if ticker:
        # Exchange tickers: exact uppercase token only.
        return re.compile(rf"(?<![A-Za-z0-9]){re.escape(alias.upper())}(?![A-Za-z0-9])")
    if len(alias) < 4:
        return None
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])", re.IGNORECASE)


def _detect_role(text: str, start: int, end: int, *, in_headline: bool) -> str:
    window = text[max(0, start - _WINDOW): min(len(text), end + _WINDOW)].lower()
    for role, cues in ROLE_CUES.items():
        if any(cue in window for cue in cues):
            return role
    return "subject" if in_headline else "mentioned"


def _match_type(ref: InstrumentRef, alias: str, is_ticker: bool) -> str:
    if is_ticker:
        return "ticker"
    if alias.strip().lower() == ref.name.strip().lower():
        return "name"
    return "alias"


# Match kinds, strongest evidence first. Ticker-like kinds share one namespace
# for ambiguity detection: "TCS" the ticker and "TCS" the acronym of Tata
# Consultancy Services are the same surface form and must not silently win.
_KIND_PRIORITY = {"name": 0, "normalized_name": 1, "alias": 2, "abbreviation": 3, "ticker": 4}
_TICKERISH_KINDS = {"ticker", "abbreviation"}


def acronym_for(name: str) -> str:
    """Initials abbreviation of a company name, e.g. Tata Consultancy Services -> TCS."""
    words = [
        word for word in re.findall(r"[a-z0-9]+", (name or "").lower())
        if word not in _NAME_SUFFIXES and len(word) >= 2
    ]
    if len(words) < 2:
        return ""
    acronym = "".join(word[0] for word in words).upper()
    if len(acronym) < 3 or len(acronym) > 6 or acronym in TICKER_BLACKLIST:
        return ""
    return acronym


def _surface_keys(ref: InstrumentRef) -> list[tuple[str, str, str]]:
    """(namespace, key, kind) for every surface form that can identify this ref."""
    keys: list[tuple[str, str, str]] = []
    name_key = normalize_company_name(ref.name)
    if name_key:
        keys.append(("name", name_key, "normalized_name"))
    for alias in ref.aliases:
        alias_key = normalize_company_name(alias)
        if alias_key:
            keys.append(("name", alias_key, "alias"))
    if len(ref.ticker) >= 2 and ref.ticker.upper() not in TICKER_BLACKLIST:
        keys.append(("tickerish", ref.ticker.upper(), "ticker"))
    acronym = acronym_for(ref.name)
    if acronym:
        keys.append(("tickerish", acronym, "abbreviation"))
    for alias in ref.aliases:
        token = alias.strip()
        if (
            len(token) >= 3
            and token.isupper()
            and token not in TICKER_BLACKLIST
            and not token[0].isdigit()
        ):
            keys.append(("tickerish", token, "abbreviation"))
    return keys


def _build_surface_index(universe: list[InstrumentRef]) -> dict[tuple[str, str], list[tuple[InstrumentRef, str]]]:
    index: dict[tuple[str, str], list[tuple[InstrumentRef, str]]] = {}
    for ref in universe:
        for namespace, key, kind in _surface_keys(ref):
            index.setdefault((namespace, key), []).append((ref, kind))
    return index


def _excerpt(text: str, start: int, end: int, width: int = 60) -> str:
    snippet = text[max(0, start - width): min(len(text), end + width)]
    return " ".join(snippet.split())


def classify_mapping(
    *,
    role: str,
    relevance: float,
    confidence: float,
    in_headline: bool,
    match_type: str,
    asset_type: str,
    is_benchmark: bool,
    event_category: str,
    sector_matched: bool,
    source_reliability: str,
) -> str:
    """Map a mention to DIRECT / INDIRECT / SECTOR_LEVEL / MARKET_WIDE / UNVERIFIED."""
    if in_headline and role == "subject":
        return "DIRECT"
    if (asset_type in {"index", "etf"} or is_benchmark) and event_category in MACRO_CATEGORIES:
        return "MARKET_WIDE"
    if role in {"supplier", "competitor", "subsidiary"}:
        return "INDIRECT"
    if sector_matched:
        return "SECTOR_LEVEL"
    if source_reliability == "D" and not in_headline:
        return "UNVERIFIED"
    if match_type == "ticker" and not in_headline:
        return "UNVERIFIED"
    if confidence < 0.55 or relevance < 0.45:
        return "UNVERIFIED"
    return "INDIRECT"


def extract_entities(
    text: str,
    universe: list[InstrumentRef],
    *,
    headline: str | None = None,
    sentiment: str = "neutral",
    limit: int = 10,
    source_reliability: str = "B",
    event_category: str = "other",
    sector_hint: str | None = None,
) -> list[EntityMatch]:
    """Match company names, aliases and uppercase tickers in untrusted text."""
    if not text:
        return []
    headline = headline or ""
    candidates: list[tuple[int, int, InstrumentRef, str, str]] = []

    for ref in universe:
        # (surface form, match kind). Normalized names resolve suffix variants
        # ("Reliance Industries" for "Reliance Industries Ltd"); abbreviations
        # only match as uppercase tokens, like tickers.
        patterns: list[tuple[str, str]] = [(ref.name, "name")]
        normalized = normalize_company_name(ref.name)
        if normalized and normalized != ref.name.strip().lower():
            patterns.append((normalized, "normalized_name"))
        for alias in ref.aliases:
            patterns.append((alias, "alias"))
        acronym = acronym_for(ref.name)
        if acronym and acronym != ref.ticker.upper():
            patterns.append((acronym, "abbreviation"))
        if len(ref.ticker) >= 2 and ref.ticker.upper() not in TICKER_BLACKLIST:
            patterns.append((ref.ticker, "ticker"))

        for alias, kind in patterns:
            pattern = _alias_pattern(alias, ticker=kind in _TICKERISH_KINDS)
            if pattern is None:
                continue
            for match in pattern.finditer(text):
                # Normalized-name patterns are lowercase search strings; report
                # the surface form actually present in the text instead.
                display = match.group(0) if kind == "normalized_name" else alias
                candidates.append((match.start(), match.end(), ref, display, kind))

    # Longest match first, then strongest kind (full name beats ticker).
    candidates.sort(key=lambda c: (-(c[1] - c[0]), _KIND_PRIORITY.get(c[4], 5)))
    occupied: list[tuple[int, int]] = []
    grouped: dict[str, list[tuple[int, int, str, str]]] = {}
    for start, end, ref, alias, kind in candidates:
        if any(start < o_end and end > o_start for o_start, o_end in occupied):
            continue
        occupied.append((start, end))
        grouped.setdefault(ref.id, []).append((start, end, alias, kind))

    surface_index = _build_surface_index(universe)

    matches: list[EntityMatch] = []
    by_id = {ref.id: ref for ref in universe}
    for instrument_id, hits in grouped.items():
        ref = by_id[instrument_id]
        first_start, first_end, best_alias, match_kind = hits[0]
        in_headline = bool(headline) and best_alias.lower() in headline.lower()
        role = _detect_role(text, first_start, first_end, in_headline=in_headline)
        match_type = match_kind
        mentions = len(hits)
        is_ticker = match_kind in _TICKERISH_KINDS

        weight = 0.55 if is_ticker else 1.0
        relevance = min(
            0.95,
            0.30 + 0.30 * weight + 0.08 * min(mentions - 1, 3) + (0.15 if in_headline else 0.0),
        )
        match_factor = {
            "name": 1.0, "normalized_name": 0.95, "alias": 0.9, "abbreviation": 0.75, "ticker": 0.7,
        }[match_type]
        reliability_factor = RELIABILITY_FACTOR.get(source_reliability, 0.9)
        confidence = min(
            0.95,
            (
                0.40
                + 0.25 * match_factor
                + 0.05 * min(mentions, 3)
                + (0.10 if in_headline else 0.0)
            )
            * reliability_factor,
        )
        sector_matched = bool(
            sector_hint and ref.sector and sector_hint.lower() == ref.sector.lower() and not in_headline
        )
        mapping_class = classify_mapping(
            role=role,
            relevance=relevance,
            confidence=confidence,
            in_headline=in_headline,
            match_type=match_type,
            asset_type=ref.asset_type,
            is_benchmark=ref.is_benchmark,
            event_category=event_category,
            sector_matched=sector_matched,
            source_reliability=source_reliability,
        )

        # Ambiguity: the same surface form identifies several instruments
        # (shared alias, cross-exchange ticker collision, acronym clash).
        # Never guess: cap confidence, force UNVERIFIED, and record every
        # candidate so a reviewer can resolve it explicitly.
        if match_type in _TICKERISH_KINDS:
            surface_key = ("tickerish", best_alias.strip().upper())
        else:
            surface_key = ("name", normalize_company_name(best_alias))
        entries = surface_index.get(surface_key, [])
        candidate_ids = {entry_ref.id for entry_ref, _ in entries}
        exempt_full_name = match_type == "name" and all(
            other_kind in {"alias", "ticker", "abbreviation"}
            for other_ref, other_kind in entries
            if other_ref.id != ref.id
        )
        resolution_state = "matched"
        ambiguous_candidates: list[dict] = []
        if len(candidate_ids) > 1 and not exempt_full_name:
            resolution_state = "ambiguous"
            confidence = min(confidence, 0.45)
            mapping_class = "UNVERIFIED"
            seen_candidates: set[str] = set()
            for entry_ref, entry_kind in entries:
                if entry_ref.id in seen_candidates:
                    continue
                seen_candidates.add(entry_ref.id)
                ambiguous_candidates.append(
                    {
                        "instrument_id": entry_ref.id,
                        "ticker": entry_ref.ticker,
                        "exchange": entry_ref.exchange,
                        "company_name": entry_ref.name,
                        "matched_via": entry_kind,
                    }
                )

        rationale = (
            f"{match_type} match '{best_alias}'"
            f"{' in headline' if in_headline else ' in body'}; role cue '{role}'; "
            f"classified {mapping_class} by mapping rules. Lexical evidence only - "
            "a mention is not proof of causation or material impact."
        )
        if resolution_state == "ambiguous":
            rationale += (
                " The same surface form also matches other instruments; held "
                "UNVERIFIED for review instead of guessing."
            )
        evidence = {
            "matched_alias": best_alias,
            "match_type": match_type,
            "normalized_alias": (
                best_alias.strip().upper() if is_ticker else normalize_company_name(best_alias)
            ),
            "resolution_state": resolution_state,
            "ambiguous_candidates": ambiguous_candidates,
            "excerpt": _excerpt(text, first_start, first_end),
            "rationale": rationale,
            "headline_match": in_headline,
            "mentions": mentions,
            "method": "lexical_exact_word_boundary",
            "source_reliability": source_reliability,
            "event_category": event_category,
            "sector_matched": sector_matched,
            "parent_instrument_id": ref.parent_instrument_id,
            "asset_type": ref.asset_type,
        }
        matches.append(
            EntityMatch(
                instrument_id=ref.id,
                ticker=ref.ticker,
                exchange=ref.exchange,
                company_name=ref.name,
                role=role,
                relevance=round(relevance, 4),
                sentiment=sentiment,
                confidence=round(confidence, 4),
                matched_alias=best_alias,
                mentions=mentions,
                mapping_class=mapping_class,
                evidence=evidence,
                resolution_state=resolution_state,
                ambiguous_candidates=ambiguous_candidates,
            )
        )

    matches.sort(key=lambda m: m.relevance, reverse=True)
    return matches[:limit]


# --------------------------------------------------------------------------- #
# Non-instrument mentions: stored as unresolved text evidence, never as
# confirmed entities. Confidence here is a lexical match score for the stated
# method (exact lexicon hit, title pattern, ...), not a probability that an
# unstated relationship exists.
# --------------------------------------------------------------------------- #

REGULATOR_LEXICON: dict[str, str] = {
    "sebi": "Securities and Exchange Board of India",
    "rbi": "Reserve Bank of India",
    "reserve bank of india": "Reserve Bank of India",
    "sec": "U.S. Securities and Exchange Commission",
    "securities and exchange commission": "U.S. Securities and Exchange Commission",
    "federal reserve": "Federal Reserve",
    "fca": "Financial Conduct Authority",
    "ecb": "European Central Bank",
    "european central bank": "European Central Bank",
    "esma": "European Securities and Markets Authority",
    "nse": "National Stock Exchange of India",
    "bse": "BSE Ltd",
}

GOVERNMENT_LEXICON: dict[str, str] = {
    "government of india": "Government of India",
    "ministry of finance": "Ministry of Finance",
    "finance ministry": "Finance Ministry",
    "white house": "White House",
    "us treasury": "U.S. Treasury",
    "u.s. treasury": "U.S. Treasury",
    "downing street": "Downing Street",
}

COUNTRY_LEXICON: dict[str, str] = {
    "india": "IN",
    "indian": "IN",
    "united states": "US",
    "usa": "US",
    "america": "US",
    "american": "US",
    "united kingdom": "GB",
    "britain": "GB",
    "british": "GB",
    "japan": "JP",
    "japanese": "JP",
    "germany": "DE",
    "german": "DE",
    "france": "FR",
    "french": "FR",
    "hong kong": "HK",
    "china": "CN",
    "chinese": "CN",
    "canada": "CA",
    "canadian": "CA",
    "australia": "AU",
    "australian": "AU",
}

EXECUTIVE_TITLE_RE = re.compile(
    r"\b(Chief Executive Officer|Chief Financial Officer|Chief Operating Officer|"
    r"Managing Director|Chairman|Vice Chairman|CEO|CFO|COO)\s+"
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b"
)
PRODUCT_CUE_RE = re.compile(
    r"\b(?:launched|unveiled|released|rolls out|rolled out)\s+"
    r"(?:the\s+|its\s+|a\s+|an\s+|new\s+)?"
    r"([A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*)*)"
)

# Lexical match confidence per method. Deliberately modest for pattern-only
# methods; these feed the review queue thresholds, not any impact claim.
_MENTION_CONFIDENCE = {
    "lexicon_exact": 0.9,
    "executive_title_pattern": 0.75,
    "sector_phrase": 0.7,
    "country_name": 0.8,
    "product_launch_cue": 0.5,
}


@dataclass
class EntityMention:
    mention_text: str
    mention_type: str  # executive|government_body|regulator|product|sector|country
    confidence: float
    evidence: dict = field(default_factory=dict)
    resolved_instrument_id: str | None = None
    resolution_state: str = "unresolved"


def _mention(text: str, start: int, end: int, surface: str, mtype: str, method: str, extra: dict | None = None) -> EntityMention:
    evidence = {
        "method": method,
        "excerpt": _excerpt(text, start, end),
        "matched_span": surface,
    }
    if extra:
        evidence.update(extra)
    return EntityMention(
        mention_text=surface[:255],
        mention_type=mtype,
        confidence=_MENTION_CONFIDENCE[method],
        evidence=evidence,
        resolution_state="unresolved",
    )


def extract_mentions(text: str, universe: list[InstrumentRef]) -> list[EntityMention]:
    """Extract executive/regulator/govt/sector/country/product mentions.

    Everything returned is explicitly unresolved: a mention records that the
    text named something, never that it caused or was affected by the event.
    Instrument linking stays with :func:`extract_entities`.
    """
    if not text:
        return []
    found: dict[tuple[str, str], EntityMention] = {}

    def add(mention: EntityMention) -> None:
        key = (mention.mention_type, mention.mention_text.lower())
        existing = found.get(key)
        if existing is None or mention.confidence > existing.confidence:
            found[key] = mention

    lowered = text.lower()
    for phrase, canonical in REGULATOR_LEXICON.items():
        for match in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])", lowered):
            surface = text[match.start(): match.end()] if phrase.islower() and len(phrase) > 4 else phrase.upper()
            add(_mention(text, match.start(), match.end(), canonical, "regulator", "lexicon_exact",
                         {"lexicon_key": phrase, "surface_form": surface}))
    for phrase, canonical in GOVERNMENT_LEXICON.items():
        for match in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])", lowered):
            add(_mention(text, match.start(), match.end(), canonical, "government_body", "lexicon_exact",
                         {"lexicon_key": phrase}))
    for phrase, code in COUNTRY_LEXICON.items():
        for match in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])", lowered):
            surface = text[match.start(): match.end()]
            add(_mention(text, match.start(), match.end(), surface, "country", "country_name",
                         {"country_code": code, "lexicon_key": phrase}))
    for match in EXECUTIVE_TITLE_RE.finditer(text):
        title, person = match.group(1), match.group(2)
        add(_mention(text, match.start(), match.end(), person, "executive", "executive_title_pattern",
                     {"title": title}))
    sectors = sorted({ref.sector for ref in universe if ref.sector}, key=len, reverse=True)
    for sector in sectors:
        pattern = re.compile(
            rf"\b{re.escape(sector)}\s+(sector|stocks|shares|companies)\b", re.IGNORECASE
        )
        for match in pattern.finditer(text):
            add(_mention(text, match.start(), match.end(), match.group(0), "sector", "sector_phrase",
                         {"sector": sector}))
    for match in PRODUCT_CUE_RE.finditer(text):
        product = match.group(1).strip()
        if product.lower() in {"a", "an", "the", "its", "new"}:
            continue
        add(_mention(text, match.start(), match.end(), product, "product", "product_launch_cue",
                     {"cue": match.group(0).split()[0].lower()}))

    return sorted(found.values(), key=lambda m: -m.confidence)[:20]
