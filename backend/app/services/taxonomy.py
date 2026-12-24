"""Event taxonomy and keyword classifier.

Categories are plain strings stored in a text column, so new categories can be
added here (or supplied by a model) without a database migration.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CategorySpec:
    key: str
    label: str
    keywords: tuple[str, ...]
    # Signed prior used only by the heuristic baseline, NOT a calibrated effect.
    direction_prior: float = 0.0
    impact_prior: float = 0.5
    industry: str | None = None


CATEGORY_SPECS: tuple[CategorySpec, ...] = (
    CategorySpec("earnings_surprise", "Earnings surprise",
                 ("earnings beat", "earnings miss", "quarterly results", "q1 results", "q2 results",
                  "q3 results", "q4 results", "profit jumps", "profit falls", "net profit", "revenue beat"),
                 direction_prior=0.15, impact_prior=0.8),
    CategorySpec("revenue_growth", "Revenue growth", ("revenue growth", "sales growth", "topline", "record revenue"),
                 direction_prior=0.2, impact_prior=0.6),
    CategorySpec("profit_warning", "Profit warning", ("profit warning", "guidance cut", "lowers guidance",
                                                      "cuts forecast", "profit alert"),
                 direction_prior=-0.45, impact_prior=0.8),
    CategorySpec("acquisition", "Acquisition", ("acquisition", "acquires", "acquired by", "takeover bid"),
                 direction_prior=0.1, impact_prior=0.7),
    CategorySpec("merger", "Merger", ("merger", "merges with", "amalgamation", "scheme of arrangement"),
                 direction_prior=0.08, impact_prior=0.7),
    CategorySpec("buyback", "Buyback", ("buyback", "share repurchase", "repurchase programme"),
                 direction_prior=0.15, impact_prior=0.5),
    CategorySpec("dividend", "Dividend", ("dividend", "interim dividend", "final dividend", "record date"),
                 direction_prior=0.06, impact_prior=0.4),
    CategorySpec("management_change", "Management change", ("appointed", "resigns", "resignation", "steps down",
                                                             "board approves", "new ceo", "new cfo", "managing director"),
                 direction_prior=-0.03, impact_prior=0.5),
    CategorySpec("ceo_resignation", "CEO resignation", ("ceo resigns", "ceo steps down", "chief executive resigns"),
                 direction_prior=-0.2, impact_prior=0.7),
    CategorySpec("regulatory_investigation", "Regulatory investigation",
                 ("investigation", "probe", "show cause", "sebi orders", "sec investigation", "enforcement action"),
                 direction_prior=-0.3, impact_prior=0.7),
    CategorySpec("regulation", "Regulation",
                 ("new regulation", "regulations", "regulatory framework", "issues circular",
                  "new circular", "compliance requirement", "draft rules", "notifies rules"),
                 direction_prior=-0.05, impact_prior=0.55),
    CategorySpec("lawsuit", "Litigation / lawsuit", ("lawsuit", "litigation", "class action", "court", "tribunal"),
                 direction_prior=-0.12, impact_prior=0.45),
    CategorySpec("bankruptcy", "Bankruptcy", ("bankruptcy", "insolvency", "chapter 11", "administration"),
                 direction_prior=-0.5, impact_prior=0.95),
    CategorySpec("debt_default", "Debt default", ("default", "downgrade", "credit rating cut", "npa"),
                 direction_prior=-0.4, impact_prior=0.8),
    CategorySpec("product_launch", "Product launch", ("launches", "unveils", "new product", "goes live", "rollout"),
                 direction_prior=0.08, impact_prior=0.35),
    CategorySpec("product_failure", "Product failure", ("recall", "defect", "failure", "outage", "suspended"),
                 direction_prior=-0.15, impact_prior=0.5),
    CategorySpec("clinical_trial", "Clinical trial results",
                 ("clinical trial", "phase i", "phase ii", "phase iii", "trial results", "efficacy"),
                 direction_prior=0.05, impact_prior=0.8, industry="Healthcare"),
    CategorySpec("fda_approval", "FDA approval", ("fda approves", "fda approval", "approval granted", "clearance"),
                 direction_prior=0.3, impact_prior=0.8, industry="Healthcare"),
    CategorySpec("patent_approval", "Patent approval", ("patent", "granted patent"),
                 direction_prior=0.05, impact_prior=0.3),
    CategorySpec("government_contract", "Government contract",
                 ("contract awarded", "wins order", "defence contract", "tender", "order win"),
                 direction_prior=0.2, impact_prior=0.6),
    CategorySpec("analyst_upgrade", "Analyst upgrade", ("upgrade", "target price raised", "buy rating", "outperform"),
                 direction_prior=0.18, impact_prior=0.4),
    CategorySpec("analyst_downgrade", "Analyst downgrade", ("downgrade", "target price cut", "sell rating", "underperform"),
                 direction_prior=-0.18, impact_prior=0.4),
    CategorySpec("insider_transaction", "Insider transactions", ("insider", "promoter stake", "stake sale", "block deal"),
                 direction_prior=-0.02, impact_prior=0.35),
    CategorySpec("institutional_investment", "Institutional investment",
                 ("fii", "dii", "institutional investors", "bulk deal", "fund investment", "qip"),
                 direction_prior=0.05, impact_prior=0.3),
    CategorySpec("short_selling", "Short selling", ("short interest", "short seller report", "hindenburg"),
                 direction_prior=-0.25, impact_prior=0.6),
    CategorySpec("fraud_allegation", "Fraud allegations", ("fraud", "accounting irregularities", "whistleblower",
                                                            "money laundering", "misappropriation"),
                 direction_prior=-0.45, impact_prior=0.85),
    CategorySpec("cyberattack", "Cyberattack", ("cyberattack", "ransomware", "hacked"),
                 direction_prior=-0.15, impact_prior=0.55),
    CategorySpec("data_breach", "Data breach", ("data breach", "leaked customer data"),
                 direction_prior=-0.15, impact_prior=0.5),
    CategorySpec("supply_chain_disruption", "Supply-chain disruption",
                 ("supply chain", "shortage", "port congestion", "shipping disruption", "red sea"),
                 direction_prior=-0.12, impact_prior=0.5),
    CategorySpec("export_restriction", "Export restriction", ("export ban", "export restriction", "export control"),
                 direction_prior=-0.15, impact_prior=0.6),
    CategorySpec("import_restriction", "Import restriction", ("import ban", "import duty", "import restriction"),
                 direction_prior=-0.1, impact_prior=0.5),
    CategorySpec("tariffs", "Tariffs", ("tariff", "customs duty", "trade war"),
                 direction_prior=-0.12, impact_prior=0.55),
    CategorySpec("interest_rate_change", "Interest rate changes",
                 ("repo rate", "interest rate", "rate hike", "rate cut", "fomc", "monetary policy", "fed decision"),
                 direction_prior=-0.05, impact_prior=0.7),
    CategorySpec("inflation", "Inflation", ("inflation", "cpi", "wpi", "consumer price index"),
                 direction_prior=-0.05, impact_prior=0.55),
    CategorySpec("geopolitical", "Geopolitical developments", ("war", "sanctions", "conflict", "election", "coup", "border"),
                 direction_prior=-0.1, impact_prior=0.6),
    CategorySpec("natural_disaster", "Natural disasters", ("earthquake", "flood", "cyclone", "hurricane", "drought"),
                 direction_prior=-0.1, impact_prior=0.5),
    CategorySpec("commodity_shock", "Commodity price shocks", ("crude oil", "brent", "gold price", "copper", "opec"),
                 direction_prior=-0.02, impact_prior=0.55),
    CategorySpec("macro_release", "Macroeconomic release", ("gdp", "pmi", "payroll", "unemployment", "jobless claims"),
                 direction_prior=0.0, impact_prior=0.5),
    CategorySpec("other", "Other", (), direction_prior=0.0, impact_prior=0.3),
)

CATEGORY_BY_KEY = {spec.key: spec for spec in CATEGORY_SPECS}
CATEGORY_KEYS = tuple(spec.key for spec in CATEGORY_SPECS)


@dataclass
class Classification:
    category: str
    matched_keywords: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)


def classify_text(text: str, headline: str | None = None) -> Classification:
    """Keyword-based category classifier used as a deterministic baseline.

    Headline hits are weighted double: they describe the event itself, while
    summary hits are often incidental context. A trained classifier
    (DeBERTa/Qwen) can replace this through the model registry; this function
    remains the always-available fallback.
    """
    lowered = text.lower()
    headline_lowered = (headline or "").lower()
    scores: dict[str, float] = {}
    matched: dict[str, list[str]] = {}
    for spec in CATEGORY_SPECS:
        hits = [kw for kw in spec.keywords if kw in lowered]
        if not hits:
            continue
        weight = sum(0.5 + min(len(h.split()), 3) * 0.25 for h in hits)
        headline_hits = [kw for kw in spec.keywords if kw in headline_lowered]
        weight += sum((0.5 + min(len(h.split()), 3) * 0.25) for h in headline_hits)
        scores[spec.key] = round(weight, 4)
        matched[spec.key] = list(dict.fromkeys(headline_hits + hits))
    if not scores:
        return Classification(category="other")
    best = max(scores, key=scores.get)
    return Classification(category=best, matched_keywords=matched[best], scores=scores)
