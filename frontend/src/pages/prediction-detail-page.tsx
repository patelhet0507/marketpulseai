import { ArrowLeft, ExternalLink } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { PageHeader } from "@/components/common/page-header";
import { ProbabilityBar } from "@/components/common/probability-bar";
import { CalibrationBadge, DirectionBadge, ImpactBadge, StatusBadge, SyntheticBadge } from "@/components/common/domain-badges";
import { Section } from "@/components/common/section";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/useApi";
import { api } from "@/lib/api";
import type { Prediction } from "@/lib/types";
import { formatDateTime, formatPercent, formatSignedPercent, titleCase } from "@/lib/utils";

function objectValue(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

export default function PredictionDetailPage() {
  const { predictionId } = useParams<{ predictionId: string }>();
  const { data, loading, error, refetch } = useApi(
    () => api.get<Prediction>(`/predictions/${predictionId}`),
    [predictionId],
  );

  if (loading) return <div className="space-y-4"><Skeleton className="h-12 w-3/4" /><Skeleton className="h-72" /><Skeleton className="h-48" /></div>;
  if (error) return <ErrorState message={error} onRetry={refetch} />;
  if (!data) return <EmptyState title="Prediction not found" />;

  const p = data;
  const snapshot = objectValue(p.data_snapshot);
  const market = objectValue(snapshot.market_features);
  const predictedAt = p.predicted_at;

  return (
    <div className="space-y-4">
      <Link to="/predictions" className="focus-ring inline-flex min-h-11 items-center gap-1 rounded px-2 text-xs text-muted hover:text-ink">
        <ArrowLeft className="h-4 w-4" /> Back to predictions
      </Link>
      <PageHeader
        eyebrow="Immutable model record"
        title={`${p.ticker ?? "Instrument"} · ${titleCase(p.direction)}`}
        description={`${p.model_name ?? "Unknown model"}${p.model_version ? ` v${p.model_version}` : ""} · created ${formatDateTime(predictedAt)}`}
      />
      <DataModeBanner mode={p.is_synthetic ? "demo" : "live"} />

      <Card className="space-y-4 p-4 sm:p-5">
        <div className="flex flex-wrap items-center gap-2">
          <DirectionBadge direction={p.direction} />
          <ImpactBadge impact={p.impact_category} />
          <Badge variant="outline">{p.horizon_days}-day horizon</Badge>
          <CalibrationBadge calibrated={p.is_calibrated} />
          <StatusBadge status={p.status} />
          {p.is_synthetic ? <SyntheticBadge /> : null}
        </div>
        <p className="text-[10px] font-semibold uppercase tracking-wider text-accent">Model prediction · directional probabilities</p>
        <ProbabilityBar bullish={p.p_bullish} bearish={p.p_bearish} neutral={p.p_neutral} showLegend />
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="rounded-lg border border-line p-3"><p className="text-[10px] text-muted">Model confidence · not calibration</p><p className="mono mt-1 text-lg">{formatPercent(p.confidence)}</p></div>
          <div className="rounded-lg border border-line p-3"><p className="text-[10px] text-muted">Model-estimated abnormal return</p><p className="mono mt-1 text-lg">{formatSignedPercent(p.expected_abnormal_return)}</p></div>
          <div className="rounded-lg border border-line p-3"><p className="text-[10px] text-muted">Evidence quality stored with prediction</p><p className="mono mt-1 text-lg">{formatPercent(p.evidence_quality)}</p></div>
        </div>
        <p className="text-[10px] leading-5 text-muted">These values are model outputs, not verified market facts or investment advice. Calibration is {p.is_calibrated ? "marked by the registered model record" : "not verified"}.</p>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Section title="Triggering event" description="Stored event record used as model input.">
          <div className="space-y-2 p-4 text-xs">
            {p.headline ? <Link to={`/events/${p.event_id}`} className="font-medium text-accent hover:underline">{p.headline}</Link> : <Link to={`/events/${p.event_id}`} className="text-accent hover:underline">Open triggering event</Link>}
            <div className="flex flex-wrap gap-2 text-[10px] text-muted">
              <span>Published: {typeof snapshot.event_published_at === "string" ? formatDateTime(snapshot.event_published_at) : "unavailable"}</span>
              <span>First seen: {typeof snapshot.event_first_seen_at === "string" ? formatDateTime(snapshot.event_first_seen_at) : "unavailable"}</span>
            </div>
            <Link to={`/stocks/${p.instrument_id}`} className="inline-flex min-h-11 items-center text-accent hover:underline">{p.company_name ?? p.ticker ?? p.instrument_id} · {p.exchange ?? ""}</Link>
          </div>
        </Section>

        <Section title="Historical market observation at prediction time" description="Only the stored pre-prediction feature snapshot is shown here; it is not the future outcome.">
          {Object.keys(market).length === 0 ? <EmptyState title="No market feature snapshot stored" /> : (
            <dl className="grid grid-cols-1 gap-2 p-4 text-xs sm:grid-cols-2">
              {[
                ["Last stored close", market.last_close == null ? "not available" : String(market.last_close)],
                ["Observation time", typeof market.last_price_at === "string" ? formatDateTime(market.last_price_at) : "not recorded"],
                ["Source", String(market.price_source ?? "unknown")],
                ["5-session return", market.return_5d == null ? "not available" : formatSignedPercent(Number(market.return_5d))],
                ["Annualized 20-session volatility", market.volatility_20d_annualized == null ? "not available" : formatPercent(Number(market.volatility_20d_annualized))],
                ["Bars used", String(market.bars_used ?? "not available")],
              ].map(([label, value]) => <div key={label} className="rounded border border-line/60 p-2"><dt className="text-[10px] text-muted">{label}</dt><dd className="mono mt-1 break-all">{value}</dd></div>)}
            </dl>
          )}
          {market.includes_synthetic_prices === true ? <p className="px-4 pb-3 text-[10px] text-warn">Historical feature snapshot includes synthetic price data.</p> : null}
        </Section>

        <Section title="Model explanation and supporting evidence" description="Model-generated explanation is an interpretation, not a verified fact.">
          <div className="space-y-3 p-4 text-xs">
            {p.explanation ? <p className="leading-6">{p.explanation}</p> : <p className="text-muted">No explanation was stored.</p>}
            {p.source_urls.length > 0 ? <ul className="space-y-1">{p.source_urls.map((url) => <li key={url}><a href={url} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-11 items-center gap-1 break-all text-accent hover:underline"><ExternalLink className="h-3.5 w-3.5 shrink-0" />{url}</a></li>)}</ul> : <p className="text-[10px] text-muted">No supporting source URLs were stored on the prediction.</p>}
            {p.risk_factors.length > 0 ? <div><h3 className="font-semibold text-warn">Model-listed risks</h3><ul className="mt-1 list-inside list-disc">{p.risk_factors.map((risk) => <li key={risk}>{risk}</li>)}</ul></div> : null}
            {p.missing_information.length > 0 ? <div><h3 className="font-semibold text-muted">Missing information noted by model</h3><ul className="mt-1 list-inside list-disc">{p.missing_information.map((item) => <li key={item}>{item}</li>)}</ul></div> : null}
          </div>
        </Section>

        <Section title="Actual future outcome" description="Outcome data is separate from the model prediction and appears only after evaluation.">
          {p.outcome ? (
            <div className="space-y-2 p-4 text-xs">
              <div className="flex flex-wrap items-center gap-2"><Badge variant="bull">ACTUAL OUTCOME · {p.outcome.outcome_label}</Badge>{p.outcome.is_synthetic ? <SyntheticBadge /> : null}</div>
              <dl className="grid gap-2 sm:grid-cols-2">
                {[
                  ["Outcome reference price", p.outcome.reference_price],
                  ["Future observed price", p.outcome.future_price],
                  ["Actual stock return", p.outcome.stock_return],
                  ["Actual benchmark return", p.outcome.benchmark_return],
                  ["Actual abnormal return", p.outcome.abnormal_return],
                  ["Benchmark", p.outcome.benchmark_ticker ?? p.outcome.benchmark_instrument_id],
                  ["Reference timestamp", p.outcome.reference_at],
                  ["Future observation timestamp", p.outcome.future_at],
                  ["Price source", p.outcome.price_source],
                ].map(([label, value]) => <div key={String(label)} className="rounded border border-line/60 p-2"><dt className="text-[10px] text-muted">{label}</dt><dd className="mt-1">{typeof value === "number" && String(label).includes("return") ? formatSignedPercent(value) : value == null ? "not available" : typeof value === "string" && String(label).includes("timestamp") ? formatDateTime(value) : String(value)}</dd></div>)}
              </dl>
              {p.outcome.benchmark_alignment ? <p className="text-[10px] text-muted">Benchmark alignment: {p.outcome.benchmark_alignment}; price method {p.outcome.benchmark_price_method ?? "not recorded"}.</p> : null}
            </div>
          ) : <div className="p-4"><EmptyState title="No actual outcome stored" description={`Evaluation status: ${p.status}. The future market outcome is not inferred from the prediction.`} /></div>}
        </Section>
      </div>
    </div>
  );
}
