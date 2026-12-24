# Event intelligence & entity resolution

How events are linked to instruments and other entities, how duplicate
coverage is clustered, and what is deliberately never claimed.

## Pipeline

`source document -> raw document (immutable) -> content hash -> exact/near
duplicate anchor -> classification -> entity matching -> mentions ->
clustering -> event + entity graph`. Original provider timestamps are kept
twice: normalized UTC (`published_at`) and as supplied
(`published_at_original`, `original_timezone`). Raw documents are never
rewritten by later stages or by human review.

## Entity resolution (instruments)

Deterministic lexical matching over the active instrument universe, strongest
evidence first:

1. full company name,
2. suffix-normalized name (`Reliance Industries` for `Reliance Industries Ltd`),
3. configured aliases (seeded and CSV-imported),
4. abbreviations (initials of the company name, uppercase token only),
5. tickers (uppercase token only; common-word tickers such as `IT`/`US` are
   blacklisted).

Longest match wins overlaps. Every stored link carries `evidence`:
matched surface form + kind, normalized form, headline/body position, mention
count, a text excerpt, a plain-language rationale, and the resolution state.

**Ambiguity is never guessed.** If one surface form identifies several
instruments (shared alias, the same ticker on two exchanges, an acronym
collision), the match is stored with `resolution_state=ambiguous`,
confidence capped at 0.45, `mapping_class=UNVERIFIED`, all candidates listed
in evidence, and `review_status=NEEDS_REVIEW`. A full-name match is exempt
only against weaker (alias/ticker) claims by other instruments.

Mapping classes stay distinct and heuristic: `DIRECT` (headline subject),
`INDIRECT`, `SECTOR_LEVEL`, `MARKET_WIDE` (benchmark/index instruments on
macro categories), otherwise `UNVERIFIED`. Low-confidence (< 0.55),
ticker-only body mentions and grade-D-source body mentions are forced to
`UNVERIFIED`. A mention is text evidence - the rationale in `evidence` says
so explicitly; no causality or material impact is inferred from a name
appearing in an article.

## Non-instrument mentions

Executives (title patterns), regulators and government bodies (curated
lexicons), sectors (`technology sector` phrases from the instrument
universe), countries and product-launch cues are extracted into
`event_entity_mentions`. They are stored as **unresolved** mentions with a
lexical confidence for the stated method - never as confirmed entities and
never auto-linked to an instrument. Ambiguous or low-confidence (< 0.6,
e.g. product cues) mentions appear in the review queue under
`item_type=entity_mention`.

## Story clustering

Reports judged to describe the same story (exact content hash, or
near-duplicate similarity >= 0.72 within the dedup window) are preserved as
separate events in one `event_clusters` row - each keeps its own source,
timestamps, category and sentiment. The ingestion result still reports
`duplicate`, so clustered copies never trigger duplicate predictions or
notifications; they exist so a story can be compared across sources.

`cluster_relation` per member: `primary` (lead), `duplicate_coverage`,
`update`, `correction`, `conflicting` (cue words in the text, or differing
stored category/sentiment vs the anchor). These labels are transparent
heuristics over stored text/labels, shown with the similarity score in
`GET /api/events/{id}/cluster` (members in publication order). Events
created before clustering have `cluster_id=NULL` and return a singleton
timeline with `relation=unclustered_legacy` - they are not backfilled.

## Classification

Keyword taxonomy (`services/taxonomy.py`) with headline hits weighted
double; matched cues and per-category scores are stored in event `meta` and
shown on the event page. Categories include `earnings_surprise`,
`regulation`, `regulatory_investigation`, `lawsuit` (Litigation / lawsuit),
`merger`, `acquisition`, `product_launch`, `macro_release`, `inflation`,
`interest_rate_change` and `geopolitical` (Geopolitical developments).
The classifier is a deterministic baseline, not a trained model.

## Human review

Append-only (`review.py`): decisions capture the original extracted values
server-side; corrections are stored in `review_actions` and only the
`review_status` on the source row changes. Original source content, mapping
values and historical decisions are never overwritten. A mention can only be
corrected to `resolved` together with a chosen instrument - it is never
silently promoted.

## Schema (migration `d5a91c3f82e6`)

Additive: `event_clusters`, `event_entity_mentions`, and nullable
`news_events.cluster_id` / `cluster_relation`. Downgrade drops exactly those.

## Known limitations

- Resolution is lexical (exact word-boundary), not semantic: paraphrases,
  misspellings and unlisted aliases are missed rather than guessed.
- Executives/products use open patterns; expect false positives, which is
  why they stay unresolved and low-confidence ones queue for review.
- Clustering depends on the 72h/+6h near-duplicate window and the 0.72
  shingle threshold; slow-developing stories may form separate clusters.
- Lexicon regulators/countries cover seeded markets only.
- Cluster relation labels are cue-based heuristics, not verified editorial
  judgments.
