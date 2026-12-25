import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  BrainCircuit,
  Database,
  Newspaper,
  Radio,
  RefreshCw,
  Target,
} from "lucide-react";
import { Link } from "react-router-dom";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { DirectionBadge, ImpactBadge } from "@/components/common/domain-badges";
import { PageHeader } from "@/components/common/page-header";
import { ProbabilityBar } from "@/components/common/probability-bar";
import { Section } from "@/components/common/section";
import { StatCard } from "@/components/common/stat-card";
import { EventCard } from "@/components/events/event-card";
import { LeaderboardTable } from "@/components/research/leaderboard-table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/useApi";
import { api } from "@/lib/api";
import type { DataQuality, MarketCoverage, Overview } from "@/lib/types";
import { formatChangePct, formatNumber, relativeTime, titleCase } from "@/lib/utils";

function statusVariant(label: string) {
  if (label === "REAL DATA") return "bull" as const;
  if (label === "DEMO DATA") return "demo" as const;
  if (label === "UNVERIFIED" || label === "STALE") return "warn" as const;
  return "outline" as const;
}

function Metric({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <div className="rounded-lg border border-line bg-panel2 px-3 py-2">
      <p className="text-[9px] font-semibold uppercase tracking-wider text-muted">{label}</p>
      <p className="mono mt-1 text-sm font-semibold text-ink">{value}</p>
      {hint ? <p className="mt-0.5 truncate text-[9px] text-muted">{hint}</p> : null}
    </div>
  );
}

function DataFoundation({ quality }: { quality: DataQuality }) {
  return (
    <Section
      title="Data foundation"
      description="Real vs demo separation, mapping verification, instrument coverage, freshness and provider health - all counted from the database."
    >
      <div className="flex flex-wrap gap-1.5 border-b border-line/60 px-4 py-2.5">
        {quality.statuses.map((status) => (
          <Badge key={status.label} variant={statusVariant(status.label)}>
            {status.label} · {status.count}
          </Badge>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2 p-3 sm:grid-cols-3 xl:grid-cols-6">
        <Metric label="Real events" value={quality.real_events} hint="is_synthetic = false" />
        <Metric label="Demo events" value={quality.demo_events} hint="clearly labelled" />
        <Metric label="Verified mappings" value={quality.verified_mappings} hint="class ≠ UNVERIFIED, conf ≥ 60%" />
        <Metric label="Unverified mappings" value={quality.unverified_mappings} hint="need review" />
        <Metric
          label="Instrument coverage"
          value={quality.instrument_coverage_pct != null ? `${quality.instrument_coverage_pct}%` : "—"}
          hint={`${quality.instruments_with_prices}/${quality.instruments_total} with prices`}
        />
        <Metric
          label="Price freshness"
          value={`${quality.fresh_instruments} fresh / ${quality.stale_instruments} stale`}
          hint={`latest ${relativeTime(quality.latest_price_at)}`}
        />
        <Metric label="Provider health" value={`${quality.provider_health.healthy ?? 0} healthy`} hint={`${quality.provider_health.failing ?? 0} failing · ${quality.provider_health.rate_limited ?? 0} rate-limited · ${quality.provider_health.backoff ?? 0} backoff`} />
        <Metric label="Failed ingests · 24h" value={quality.failed_ingestions_24h} hint="failed/timeout/malformed/429" />
        <Metric label="Latest successful ingest" value={relativeTime(quality.latest_successful_ingestion)} hint="outcome = SUCCESS" />
        <Metric label="Delayed sources" value={quality.delayed_sources} hint="never shown as real-time" />
        <Metric label="Unavailable / restricted" value={`${quality.unavailable_sources} / ${quality.restricted_sources}`} hint="no authorized access" />
        <Metric label="Not configured" value={quality.not_configured_sources} hint="missing credentials or endpoint" />
      </div>
    </Section>
  );
}

function IndexGrid({ overview }: { overview: Overview }) {
  if (overview.indices.length === 0) {
    return (
      <EmptyState
        title="No index instruments configured"
        description="Seed the instrument universe or import an exchange symbol master to see index snapshots."
      />
    );
  }
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
      {overview.indices.map((index) => {
        const up = (index.change_pct ?? 0) >= 0;
        return (
          <Card key={index.code} className="px-3.5 py-3">
            <div className="flex items-center justify-between gap-2">
              <p className="truncate text-[11px] font-medium text-ink">{index.name}</p>
              {index.is_synthetic ? <Badge variant="demo">demo</Badge> : null}
            </div>
            <div className="mt-1.5 flex items-baseline justify-between gap-2">
              <p className="mono text-lg font-semibold">{formatNumber(index.last)}</p>
              {index.change_pct != null ? (
                <span className={`mono flex items-center text-[11px] ${up ? "text-bull" : "text-bear"}`}>
                  {up ? <ArrowUpRight className="h-3 w-3" /> : <ArrowDownRight className="h-3 w-3" />}
                  {formatChangePct(index.change_pct)}
                </span>
              ) : (
                <span className="text-[10px] text-muted">no change data</span>
              )}
            </div>
            <p className="mt-0.5 truncate text-[9px] text-muted">
              {index.code} · {index.source}
            </p>
          </Card>
        );
      })}
    </div>
  );
}

function MarketCoverageStrip() {
  const { data: coverage } = useApi(() => api.get<MarketCoverage>("/markets/coverage"), []);
  if (!coverage) return null;
  const withInstruments = coverage.exchanges.filter((row) => row.active_instruments > 0);
  const failedProviders = coverage.price_providers.filter((p) => p.state === "FAILED_LAST_ATTEMPT");
  const restrictedProviders = coverage.price_providers.filter((p) => p.restricted);
  return (
    <Section
      title="Market coverage (stored records)"
      description={`Exchanges with instruments in this database only - not full exchange listings. ${coverage.note}`}
      action={<Link to="/markets" className="text-[11px] text-accent hover:underline">Open markets</Link>}
    >
      <div className="flex flex-wrap gap-1.5 border-b border-line/60 px-4 py-2.5">
        {withInstruments.map((row) => (
          <Badge key={row.exchange_id} variant={row.real_instruments_with_prices > 0 ? "bull" : "outline"}>
            {row.code} · {row.real_instruments_with_prices}/{row.active_instruments} real-priced
            {row.demo_instruments_with_prices > 0 ? ` · ${row.demo_instruments_with_prices} demo` : ""}
            {row.missing_real_price_data > 0 ? ` · ${row.missing_real_price_data} missing` : ""}
          </Badge>
        ))}
        <Badge variant="outline">
          providers: {coverage.price_providers.map((p) => `${p.key}=${p.state}`).join(" · ")}
        </Badge>
        {failedProviders.length > 0 ? (
          <Badge variant="critical">failed: {failedProviders.map((p) => p.key).join(", ")}</Badge>
        ) : null}
        {restrictedProviders.length > 0 ? (
          <Badge variant="warn">{restrictedProviders.length} restricted provider(s) need authorization</Badge>
        ) : null}
      </div>
      <p className="px-4 py-2 text-[10px] text-muted">
        Latest real price per exchange is shown on the Markets page. Delayed, demo and unavailable data stay labelled there.
      </p>
    </Section>
  );
}

export default function OverviewPage() {
  const { data, loading, error, refetch } = useApi(() => api.get<Overview>("/overview"), []);

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-72" />
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-20" />
          ))}
        </div>
        <Skeleton className="h-40" />
        <div className="grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-96 lg:col-span-2" />
          <Skeleton className="h-96" />
        </div>
      </div>
    );
  }
  if (error) return <ErrorState message={error} onRetry={refetch} />;
  if (!data) return <EmptyState title="No overview data" />;

  const directionTotal = Object.values(data.direction_counts).reduce((a, b) => a + b, 0) || 1;

  return (
    <div className="animate-fade-in space-y-5">
      <PageHeader
        eyebrow="Terminal overview"
        title="Global Intelligence Overview"
        description="Market-moving events, company linkage, model predictions and source health in one view. Every number is traceable to a stored record."
        actions={
          <>
            <Badge variant="outline" className="h-8 px-2.5">
              <Radio className="h-3 w-3" /> {relativeTime(data.generated_at)}
            </Badge>
            <Button variant="secondary" size="sm" onClick={refetch}>
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </Button>
          </>
        }
      />

      <DataModeBanner mode={data.data_mode} />
      {data.warnings.map((warning) => (
        <div key={warning} className="rounded-lg border border-line bg-panel2 px-3.5 py-2 text-xs text-muted">
          {warning}
        </div>
      ))}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
        <StatCard label="Events · 24h" value={data.counts.events_24h ?? 0} icon={<Newspaper className="h-4 w-4" />} hint="from enabled sources" />
        <StatCard label="Predictions · 24h" value={data.counts.predictions_24h ?? 0} icon={<BrainCircuit className="h-4 w-4" />} hint="immutable snapshots" />
        <StatCard label="Evaluated" value={data.counts.evaluated_predictions ?? 0} icon={<Target className="h-4 w-4" />} hint="outcome stored" />
        <StatCard label="Enabled sources" value={data.counts.enabled_sources ?? 0} icon={<Database className="h-4 w-4" />} hint="connectors active" />
        <StatCard label="Instruments" value={data.counts.instruments ?? 0} icon={<Activity className="h-4 w-4" />} hint="mapped universe" />
      </div>

      <IndexGrid overview={data} />

      <DataFoundation quality={data.data_quality} />

      <MarketCoverageStrip />

      <div className="grid gap-4 xl:grid-cols-3">
        <Section
          title="Important global events"
          description="Latest events from the last 48 hours, newest first."
          className="xl:col-span-2"
          action={<Link to="/feed" className="text-[11px] text-accent hover:underline">Open feed</Link>}
        >
          {data.important_events.length === 0 ? (
            <EmptyState
              title="No events in the last 48 hours"
              description="Run ingestion from the Sources page to collect from GDELT or an RSS feed."
            />
          ) : (
            data.important_events.map((event) => <EventCard key={event.id} event={event} dense />)
          )}
        </Section>

        <div className="space-y-4">
          <Section title="Direction mix · 7 days" description="Across all stored predictions.">
            <div className="space-y-2.5 px-4 py-4">
              {["bullish", "bearish", "neutral", "uncertain"].map((key) => {
                const count = data.direction_counts[key] ?? 0;
                const width = Math.max(2, (count / directionTotal) * 100);
                return (
                  <div key={key}>
                    <div className="flex justify-between text-[10px]">
                      <span className="capitalize text-muted">{key}</span>
                      <span className="mono">{count}</span>
                    </div>
                    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-white/5">
                      <div
                        className={
                          key === "bullish" ? "h-full bg-bull" : key === "bearish" ? "h-full bg-bear" : "h-full bg-muted/50"
                        }
                        style={{ width: `${width}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </Section>

          <Section title="High-impact alerts" description="Critical and high-impact predictions.">
            {data.high_impact_predictions.length === 0 ? (
              <EmptyState title="No high-impact predictions yet" />
            ) : (
              <div className="divide-y divide-line/50">
                {data.high_impact_predictions.map((p) => (
                  <div key={p.id} className="px-4 py-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="mono text-xs font-medium">{p.ticker}</span>
                      <div className="flex gap-1">
                        <DirectionBadge direction={p.direction} />
                        <ImpactBadge impact={p.impact_category} />
                      </div>
                    </div>
                    <p className="mt-1 line-clamp-1 text-[11px] text-muted">{p.headline}</p>
                    <ProbabilityBar className="mt-1.5" bullish={p.p_bullish} bearish={p.p_bearish} neutral={p.p_neutral} />
                  </div>
                ))}
              </div>
            )}
          </Section>

          <Section title="Top affected stocks" description="Most predictions in the last 7 days.">
            {data.top_affected_stocks.length === 0 ? (
              <EmptyState title="No stock-linked predictions yet" />
            ) : (
              <ul className="divide-y divide-line/50">
                {data.top_affected_stocks.map((stock) => (
                  <li key={stock.instrument_id} className="flex items-center justify-between gap-2 px-4 py-2">
                    <Link to={`/stocks/${stock.instrument_id}`} className="min-w-0 hover:text-accent">
                      <span className="mono text-xs font-medium">{stock.ticker}</span>
                      <span className="ml-1.5 text-[10px] text-muted">{stock.exchange}</span>
                      <p className="truncate text-[10px] text-muted">{stock.company_name}</p>
                    </Link>
                    <div className="shrink-0 text-right">
                      <p className="mono text-xs">{stock.prediction_count}</p>
                      <p className="text-[9px] capitalize text-muted">{stock.latest_direction} · {stock.max_impact}</p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Section>
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Section title="Model performance" description="Evaluated predictions only; synthetic excluded." className="xl:col-span-2">
          <LeaderboardTable rows={data.model_performance} compact />
        </Section>
        <Section title="Active models" description="Availability is checked at runtime.">
          {data.active_models.length === 0 ? (
            <EmptyState title="No models registered" />
          ) : (
            <ul className="divide-y divide-line/50">
              {data.active_models.map((model) => (
                <li key={model.model_id} className="px-4 py-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium">{model.name} <span className="text-muted">v{model.version}</span></span>
                    <Badge variant={model.available ? "bull" : "outline"}>{model.available ? "available" : "unavailable"}</Badge>
                  </div>
                  <p className="mt-0.5 text-[10px] text-muted">
                    {titleCase(model.kind)} · {model.availability_reason}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Section title="Latest source updates" description="Most recently successful connectors." className="xl:col-span-2">
          <ul className="divide-y divide-line/50">
            {data.latest_source_updates.map((source) => (
              <li key={source.source_id} className="flex items-center justify-between gap-3 px-4 py-2 text-xs">
                <div className="min-w-0">
                  <p className="truncate font-medium">{source.name}</p>
                  <p className="text-[10px] text-muted">{titleCase(source.category)}</p>
                </div>
                <div className="shrink-0 text-right text-[10px] text-muted">
                  <p>last success {relativeTime(source.last_success_at)}</p>
                  {source.last_error ? <p className="max-w-[260px] truncate text-bear/80">{source.last_error}</p> : null}
                </div>
              </li>
            ))}
          </ul>
        </Section>
        <Section title="Colab research link" description="Pull-based job exchange status.">
          <div className="space-y-2 px-4 py-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-muted">Worker connection</span>
              <Badge variant={data.colab.connected ? "bull" : "outline"}>
                {data.colab.connected ? "connected" : "disconnected"}
              </Badge>
            </div>
            <div className="flex items-center justify-between"><span className="text-muted">Pending jobs</span><span className="mono">{data.colab.pending_jobs}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Running</span><span className="mono">{data.colab.running_jobs}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Completed</span><span className="mono">{data.colab.completed_jobs}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Failed</span><span className="mono text-bear">{data.colab.failed_jobs}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Last heartbeat</span><span className="text-[10px]">{relativeTime(data.colab.last_heartbeat)}</span></div>
            <Link to="/colab" className="mt-1 inline-block text-[11px] text-accent hover:underline">Open Colab panel →</Link>
          </div>
        </Section>
      </div>
    </div>
  );
}
