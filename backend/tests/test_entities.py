from __future__ import annotations

from app.services.entities import InstrumentRef, extract_entities

UNIVERSE = [
    InstrumentRef("1", "AAPL", "Apple Inc.", "NASDAQ", aliases=("Apple",), sector="Technology", country="US"),
    InstrumentRef("2", "RELIANCE", "Reliance Industries Ltd", "NSE", aliases=("Reliance", "RIL"), sector="Energy", country="IN"),
    InstrumentRef("3", "ITC", "ITC Ltd", "NSE", aliases=(), sector="Consumer", country="IN"),
]


def test_company_name_and_alias_match():
    matches = extract_entities("Apple Inc. beats earnings as Reliance reports", UNIVERSE)
    ids = {m.instrument_id for m in matches}
    assert ids == {"1", "2"}


def test_headline_mention_is_subject():
    matches = extract_entities(
        "Reliance wins a major contract", UNIVERSE, headline="Reliance wins a major contract"
    )
    reliance = next(m for m in matches if m.instrument_id == "2")
    assert reliance.role == "subject"
    assert reliance.relevance > 0.5


def test_summary_only_mention_is_not_subject():
    matches = extract_entities(
        "Markets fall as megacaps slide", UNIVERSE, headline="Markets fall as megacaps slide"
    )
    assert all(m.role != "subject" for m in matches)


def test_short_ticker_requires_uppercase():
    lowercase = extract_entities("it is a big company", UNIVERSE)
    assert all(m.instrument_id != "3" for m in lowercase)
    uppercase = extract_entities("ITC announces dividend", UNIVERSE, headline="ITC announces dividend")
    assert any(m.instrument_id == "3" for m in uppercase)


def test_overlapping_alias_longest_wins():
    universe = [InstrumentRef("9", "TATAMOTORS", "Tata Motors Ltd", "NSE", aliases=("Tata", "Tata Motors"))]
    matches = extract_entities("Tata Motors reports strong sales", universe)
    assert len(matches) == 1
    assert matches[0].matched_alias == "Tata Motors"


def test_no_false_positive_on_blacklisted_ticker():
    universe = [InstrumentRef("5", "US", "Some US Corp", "NYSE", aliases=())]
    matches = extract_entities("US markets rally today", universe)
    assert matches == []
