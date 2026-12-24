# Research protocol

The goal is not to produce impressive numbers. It is to produce numbers that
survive scrutiny.

## 1. Chronology first

- Split by time: **70% train / 15% validation / 15% test** by default.
- Never use a random split for event-driven market research.
- Apply an **embargo** between partitions (default 5 days) because a 3- or
  5-day prediction label can overlap the next partition.
- All records belonging to one event stay in one partition.
- A headline/content hash may appear once; syndicated copies are deduplicated
  before splitting.

The backend `chronological_split` in `services/backtest.py` is covered by tests
that assert partition ordering, embargo gaps and zero event overlap.

## 2. Leakage checklist

Before any metric is reported:

- [ ] Train timestamps are strictly before validation/test timestamps.
- [ ] Embargo gap >= the prediction horizon.
- [ ] No event or headline appears in two partitions.
- [ ] Text vectorizers / scalers are fitted on train only.
- [ ] Prices used for a label are strictly after the event timestamp.
- [ ] Reference price is the last bar **at or before** the event.
- [ ] Revised articles are not re-ingested as new information silently
      (content hash + near-duplicate detection).
- [ ] Ticker mapping is validated against the exchange symbol master.
- [ ] Market calendar/holidays are respected when selecting future bars.
- [ ] Calibration is fitted on validation only, never test.

## 3. Labels

For an event at time `t` on instrument `i`:

```
R_stock     = (P_future − P_reference) / P_reference
R_benchmark = (B_future − B_reference) / B_reference
AR          = R_stock − R_benchmark          # abnormal return
label       = bullish  if AR >  +0.5%
              bearish  if AR <  −0.5%
              neutral  otherwise
```

Reference bar = last bar at or before the event publication; future bar =
`horizon_days` trading bars later. Benchmarks: NIFTY 50 (India), SPY/S&P 500
(US), FTSE/Nikkei/DAX where mapped. If no benchmark series exists, the raw
return may be labelled but must be flagged as non-benchmark-adjusted.

Horizons: 1, 3, 5 trading days. Intraday is a later capability and requires
reliable intraday bars.

## 3b. Prediction lifecycle and outcome maturity

Lifecycle (only bookkeeping fields advance; prediction values are immutable):

```
PREDICTED -> WAITING_FOR_OUTCOME -> OUTCOME_AVAILABLE -> EVALUATED
                                   \-> EXPIRED (justified)
        \-> INVALIDATED (reason required, never after an outcome)
```

- `predicted_at`, event publication/first-seen timestamps, model name/version,
  horizon, direction, probabilities, expected abnormal return and a
  `data_snapshot` (what was known at prediction time) are stored with the
  prediction.
- Expiry defaults to event publication + `PREDICTION_EXPIRY_DAYS` (90).
- Invalidation requires a reason, is audited and is refused once an outcome
  exists.

Maturity engine:

- Horizons are counted in **exchange trading sessions** using
  `market_calendars` when configured (weekends + holidays), otherwise a
  disclosed Monday-Friday fallback.
- India and US exchanges are handled independently.
- Missing bars keep the prediction WAITING; delisted instruments and expired
  predictions become EXPIRED with an explicit reason.
- Never evaluates before the required future session exists; never labels
  missing data neutral.
- Idempotent: re-running only advances non-terminal predictions.

## 3c. Outcome provenance

Each outcome records the exact `reference_bar_id`, `future_bar_id`,
benchmark bar ids, price method (`adj_close` only when both endpoints have it,
otherwise `close` for both), benchmark alignment (`exact_session`/`asof`),
horizon and outcome availability timestamp. If the benchmark currency differs
from the instrument currency, no abnormal return is computed. A synthetic bar
anywhere in the window refuses real evaluation.

## 4. Metrics

Classification (direction):

- accuracy, balanced accuracy
- precision, recall, F1 (one-vs-rest bullish; macro where stated)
- ROC-AUC, PR-AUC (bullish)
- multiclass Brier score (uses stored probabilities)
- expected calibration error (ECE) with reliability bins
- MAE of expected abnormal return vs realized abnormal return
- false positives per day

Operational:

- coverage (evaluated / predicted)
- pending count
- abstention (`uncertain`) rate - counted as incorrect for accuracy, never
  silently dropped
- per-market, per-category, per-horizon and per-source breakdowns

## 5. Probability honesty

- A model's `confidence` is not a probability.
- `is_calibrated` is false unless a verified calibration artifact exists.
- Calibration (isotonic/Platt) is fitted on validation data and reported with
  Brier score and reliability curves on test data.
- Worker-submitted calibration claims are ignored.

## 5b. Evaluation status vocabulary

| Status | Meaning |
|---|---|
| `EVALUATED` | Enough real outcomes and probability/return metrics computed |
| `PARTIALLY_EVALUATED` | Direction metrics sufficient, return metrics not |
| `INSUFFICIENT_DATA` | Sample below `EVALUATION_MIN_SAMPLES`; metrics withheld |
| `NOT_EVALUATED` | No stored outcomes |
| `MODEL_UNAVAILABLE` | Adapter/artifact not available; never given a score |

Abstentions (`uncertain`) are reported separately. Conditional accuracy is
shown next to coverage, and a conservative accuracy counts abstentions as
errors. Groups below the minimum sample never display a metric.

## 6. Model comparison rules

- Compare models on exactly the same test events whenever possible.
- Include majority-class and always-neutral baselines.
- Report Brier/ECE, not only accuracy.
- Do not select a model on test performance and then report that same test
  performance as unbiased - use validation for selection.
- With few events, differences are noise. Report sample sizes.
- Multiple comparisons across many categories inflate apparent skill; treat
  subgroup findings as exploratory.

## 7. Profitability is a separate question

Directional accuracy says nothing about transaction costs, slippage, liquidity,
position sizing, drawdown or survivorship bias. This system does **not** claim a
trading edge. Any economic evaluation must model costs and out-of-sample
execution separately.

## 8. Synthetic data policy

Synthetic demo data exists to exercise the pipeline. It is:

- marked `is_synthetic=True` in every table,
- visibly labelled in the UI and notebooks,
- excluded from real accuracy, backtests and the leaderboard,
- never used to tune a model that is then reported on real data.

## 9. Reporting template

```markdown
Dataset: <name, version, date range, n events, markets>
Split: train/val/test counts, embargo, first/last timestamps
Label: horizon, benchmark, threshold
Model: name, version, adapter, weights/dataset licence
Metrics (test): accuracy, balanced accuracy, F1, Brier, ECE, MAE, n
Baselines: majority, neutral
Calibration: method, fitted on validation, Brier before/after
Error analysis: top confusions, category breakdown, examples
Limitations: ...
Conclusion: what is and is not supported
```

## 10. Known limitations of the current research stack

- Entity mapping relies on a starter universe and aliases; full-market symbol
  master import is not automated.
- Price history needs a permitted provider; the Yahoo endpoint is unofficial
  and disabled by default.
- Event labels use daily bars, not intraday reactions.
- The baseline heuristic is a rule system, not a trained model.
- FinBERT/Qwen/DeBERTa/XGBoost experiments require heavy dependencies and
  artifacts that are not bundled.
- No real historical outcome dataset is bundled (by design - it must come from
  actual data).
