import { ArrowLeft, Download, FileUp, Plus, Star } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { DirectionBadge, ImpactBadge } from "@/components/common/domain-badges";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { StatCard } from "@/components/common/stat-card";
import { PriceChart } from "@/components/charts/price-chart";
import { EventCard } from "@/components/events/event-card";
import { PredictionCard } from "@/components/predictions/prediction-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { SegmentedTabs } from "@/components/ui/tabs";
import { useApi } from "@/hooks/useApi";
import { ApiError, api } from "@/lib/api";
import type {
  ImportReport,
  InstrumentQuality,
  PriceFetchResult,
  PriceSeries,
  StockIntelligence,
  Watchlist,
} from "@/lib/types";
import { formatCompact, formatDate, formatNumber, formatPercent, formatPrice, formatSignedPercent, relativeTime, titleCase } from "@/lib/utils";

function humanDuration(seconds?: number | null): string {
  if (seconds == null) return "—";
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) return `${(seconds / 3600).toFixed(1)}h`;
  return `${(seconds / 86400).toFixed(1)}d`;
}

export default function StockDetailPage() {
  const { instrumentId } = useParams<{ instrumentId: string }>();
  const [tab, setTab] = useState("events");
  const [watchlistId, setWatchlistId] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [priceFile, setPriceFile] = useState<File | null>(null);
  const [priceBusy, setPriceBusy] = useState(false);
  const [priceMessage, setPriceMessage] = useState<string | null>(null);
  const [priceError, setPriceError] = useState<string | null>(null);
  const [priceReport, setPriceReport] = useState<ImportReport | null>(null);

  const { data, loading, error, refetch } = useApi(
    () =>
      Promise.all([
        api.get<StockIntelligence>(`/instruments/${instrumentId}/intelligence`),
        api.get<PriceSeries>(`/instruments/${instrumentId}/prices?limit=365`),
        api.get<InstrumentQuality>(`/instruments/${instrumentId}/data-quality`),
      ]),
    [instrumentId],
  );
  const { data: watchlists, refetch: refetchWatchlists } = useApi(
    () => api.get<Watchlist[]>("/watchlists"),
    [],
  );

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-96" />
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-20" />)}</div>
        <Skeleton className="h-80" />
      </div>
    );
  }
  if (error) return <ErrorState message={error} onRetry={refetch} />;
  if (!data) return <EmptyState title="Instrument not found" />;

  const [intelligence, prices, quality] = data;
  const instrument = intelligence.instrument;
  const latest = intelligence.latest_price;

  const fetchPrices = async () => {
    setPriceBusy(true);
    setPriceError(null);
    setPriceMessage(null);
    try {
      const result = await api.post<PriceFetchResult>(`/instruments/${instrument.id}/prices/fetch?days=365`);
      setPriceMessage(`${result.stored} bar(s) stored from ${result.provider}.`);
      refetch();
    } catch (err) {
      setPriceError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setPriceBusy(false);
    }
  };

  const importPrices = async (preview: boolean) => {
    if (!priceFile) return;
    setPriceBusy(true);
    setPriceError(null);
    setPriceMessage(null);
    setPriceReport(null);
    try {
      const csv = await priceFile.text();
      const path = preview
        ? `/instruments/${instrument.id}/prices/import/preview`
        : `/instruments/${instrument.id}/prices/import`;
      const report = await api.post<ImportReport>(path, { csv });
      setPriceReport(report);
      setPriceMessage(
        preview
          ? `Preview: ${report.imported} bar(s) would import · ${report.skipped} skipped (nothing written).`
          : `${report.imported} bar(s) imported · ${report.skipped} skipped.`,
      );
      if (report.errors.length) setPriceError(report.errors.slice(0, 3).join(" | "));
      if (report.warnings.length) setPriceMessage((prev) => `${prev} ${report.warnings.slice(0, 2).join(" | ")}`);
      if (!preview) refetch();
    } catch (err) {
      setPriceError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setPriceBusy(false);
    }
  };

  const addToWatchlist = async () => {
    if (!watchlistId) return;
    setBusy(true);
    setActionError(null);
    try {
      await api.post(`/watchlists/${watchlistId}/items`, { instrument_id: instrument.id });
      refetch();
      refetchWatchlists();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="animate-fade-in space-y-4">
      <Link to="/stocks" className="inline-flex items-center gap-1 text-[11px] text-muted hover:text-ink">
        <ArrowLeft className="h-3 w-3" /> Back to explorer
      </Link>

      <PageHeader
        eyebrow={`${instrument.exchange_code ?? "EXCHANGE"} · ${instrument.country ?? ""}`}
        title={`${instrument.name}`}
        description={`${instrument.ticker} · ${instrument.sector ?? "Unclassified"}${instrument.industry ? ` / ${instrument.industry}` : ""} · ${instrument.currency ?? ""}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {(watchlists ?? []).length > 0 ? (
              <>
                <Select value={watchlistId} aria-label="Watchlist to add this instrument to" onChange={(e) => setWatchlistId(e.target.value)} className="h-8 w-44 text-xs">
                  <option value="">Add to watchlist…</option>
                  {(watchlists ?? []).map((watchlist) => (
                    <option key={watchlist.id} value={watchlist.id}>{watchlist.name}</option>
                  ))}
                </Select>
                <Button size="sm" variant="secondary" disabled={!watchlistId || busy} onClick={addToWatchlist}>
                  <Plus className="h-3.5 w-3.5" /> Add
                </Button>
              </>
            ) : (
              <Badge variant="outline"><Star className="h-3 w-3" /> no watchlists</Badge>
            )}
          </div>
        }
      />

      <DataModeBanner mode={intelligence.data_mode} />
      {actionError ? <ErrorState message={actionError} /> : null}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
        <StatCard label="Last close" value={formatPrice(latest?.close, latest?.currency)} hint={latest ? `${latest.source} · ${relativeTime(latest.timestamp)}` : "no price data"} tone={latest?.is_synthetic ? "warn" : "default"} />
        <StatCard label="5-day change" value={formatSignedPercent(intelligence.price_change_5d)} tone={(intelligence.price_change_5d ?? 0) >= 0 ? "bull" : "bear"} />
        <StatCard label="20d volatility" value={intelligence.volatility_20d_annualized != null ? formatPercent(intelligence.volatility_20d_annualized) : "—"} hint="annualized" />
        <StatCard label="Linked events" value={intelligence.events.length} hint="mapped to this company" />
        <StatCard label="Predictions" value={intelligence.predictions.length} hint="all models & horizons" />
      </div>

      <Section
        title="Price history"
        description="Daily OHLCV from stored bars. Amber volume marks synthetic demo bars."
        action={
          latest ? (
            <Badge variant={latest.is_synthetic ? "demo" : "outline"}>
              {latest.is_synthetic ? "synthetic demo" : latest.source}
            </Badge>
          ) : null
        }
      >
        <div className="px-2 py-3">
          <PriceChart bars={prices.bars} />
        </div>
        <p className="border-t border-line/60 px-4 py-2 text-[10px] leading-4 text-muted">
          Daily bars ·{" "}
          {prices.bars.length > 0
            ? `${formatDate(prices.bars[0].timestamp)} → ${formatDate(prices.bars[prices.bars.length - 1].timestamp)}`
            : "no stored period"}{" "}
          · sources: {Object.keys(quality.sources ?? {}).join(", ") || latest?.source || "none stored"} ·{" "}
          {latest?.is_synthetic
            ? "synthetic demo bars (excluded from real evaluation)"
            : "stored bars; delayed where the provider is delayed - never real-time claims"}{" "}
          · exchange timezone {instrument.timezone ?? "unknown"}
        </p>
        <div className="flex flex-wrap items-center gap-2 border-t border-line/60 px-4 py-2.5">
          <Button size="sm" variant="secondary" onClick={fetchPrices} disabled={priceBusy}>
            <Download className="h-3.5 w-3.5" /> Fetch from Yahoo (delayed)
          </Button>
          <input
            type="file"
            accept=".csv,text/csv"
            onChange={(event) => setPriceFile(event.target.files?.[0] ?? null)}
            className="text-[10px] text-muted file:mr-2 file:rounded-md file:border file:border-line file:bg-panel2 file:px-2 file:py-1 file:text-[10px] file:text-ink"
            aria-label="Price CSV file"
          />
          <Button size="sm" variant="secondary" onClick={() => importPrices(true)} disabled={!priceFile || priceBusy}>
            Preview CSV
          </Button>
          <Button size="sm" variant="secondary" onClick={() => importPrices(false)} disabled={!priceFile || priceBusy}>
            <FileUp className="h-3.5 w-3.5" /> Import CSV
          </Button>
          <span className="text-[9px] text-muted">timestamp,open,high,low,close,volume</span>
          {priceMessage ? <span className="text-[10px] text-bull">{priceMessage}</span> : null}
          {priceError ? <span className="text-[10px] text-bear">{priceError}</span> : null}
          {priceReport ? (
            <span className="text-[10px] text-muted">
              {priceReport.rows} rows · {priceReport.preview ? "preview" : "committed"}
            </span>
          ) : null}
        </div>
        {intelligence.notes.map((note) => (
          <p key={note} className="border-t border-line/60 px-4 py-2 text-[10px] text-muted">{note}</p>
        ))}
      </Section>

      <div className="grid gap-4 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <SegmentedTabs
            value={tab}
            onChange={setTab}
            options={[
              { value: "events", label: "Events", count: intelligence.events.length },
              { value: "predictions", label: "Predictions", count: intelligence.predictions.length },
            ]}
          />
          <div className="mt-3">
            {tab === "events" ? (
              intelligence.events.length === 0 ? (
                <EmptyState title="No linked events" description="Ingestion will attach events when this company is detected." />
              ) : (
                <div className="panel overflow-hidden">
                  {intelligence.events.map((event) => (
                    <EventCard key={event.id} event={event} />
                  ))}
                </div>
              )
            ) : intelligence.predictions.length === 0 ? (
              <EmptyState title="No predictions" description="Predictions appear after an event is matched to this instrument." />
            ) : (
              <div className="space-y-2">
                {intelligence.predictions.map((prediction) => (
                  <PredictionCard key={prediction.id} prediction={prediction} showIdentity={false} />
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="space-y-4">
          <Section title="Source mix" description="Where this company's events came from.">
            {Object.keys(intelligence.source_mix).length === 0 ? (
              <p className="px-4 py-4 text-xs text-muted">No events yet.</p>
            ) : (
              <ul className="divide-y divide-line/50">
                {Object.entries(intelligence.source_mix).map(([name, count]) => (
                  <li key={name} className="flex items-center justify-between px-4 py-2 text-xs">
                    <span className="truncate text-muted">{name}</span>
                    <span className="mono">{count}</span>
                  </li>
                ))}
              </ul>
            )}
          </Section>

          <Section title="Data quality" description="Validation over stored bars. Issues are preserved, never silently deleted.">
            <dl className="divide-y divide-line/50 text-xs">
              {[
                ["Status", quality.stale ? "STALE" : "fresh"],
                ["Bars", String(quality.bars)],
                ["Last bar", quality.last_bar_at ? relativeTime(quality.last_bar_at) : "—"],
                ["Freshness", humanDuration(quality.freshness_seconds)],
                ["Missing business days", String(quality.missing_business_days)],
                ["Calendar basis", quality.calendar_fully_verified ? "official calendar (verified range)" : titleCase(quality.calendar_basis)],
                ["Suspect bars", String(quality.suspect_bars)],
                ["Synthetic bars", String(quality.synthetic_bars)],
                ["Open issues", String(quality.open_issues)],
                ["Currencies", quality.currencies.join(", ") || "—"],
                ["Adjustment", quality.adjustment_methods.join(", ") || "—"],
                ["Providers", Object.keys(quality.sources ?? {}).join(", ") || "—"],
              ].map(([label, value]) => (
                <div key={label} className="flex justify-between gap-3 px-4 py-2">
                  <dt className="text-muted">{label}</dt>
                  <dd className="max-w-[60%] truncate text-right">{value}</dd>
                </div>
              ))}
            </dl>
          </Section>

          <Section title="Company snapshot" description="Reference data only - no fabricated fundamentals.">
            <dl className="divide-y divide-line/50 text-xs">
              {[
                ["Ticker", instrument.ticker],
                ["Exchange", instrument.exchange_code ?? "—"],
                ["Timezone", instrument.timezone ?? "—"],
                ["Asset type", instrument.asset_type],
                ["Status", instrument.status],
                ["Country", instrument.country ?? "—"],
                ["Currency", instrument.currency ?? "—"],
                ["Sector", instrument.sector ?? "—"],
                ["Industry", instrument.industry ?? "—"],
                ["Aliases", (instrument.aliases ?? []).join(", ") || "—"],
                ["ISIN", instrument.isin ?? "—"],
                ["Provider symbols", Object.entries(instrument.provider_symbols ?? {}).map(([k, v]) => `${k}:${v}`).join(", ") || "—"],
                ["Parent instrument", instrument.parent_instrument_id ? instrument.parent_instrument_id.slice(0, 8) : "none"],
              ].map(([label, value]) => (
                <div key={label} className="flex justify-between gap-3 px-4 py-2">
                  <dt className="text-muted">{label}</dt>
                  <dd className="max-w-[60%] truncate text-right">{value}</dd>
                </div>
              ))}
            </dl>
          </Section>

          <Section title="Latest prediction stance" description="Uncalibrated unless marked otherwise.">
            {intelligence.predictions.length === 0 ? (
              <p className="px-4 py-4 text-xs text-muted">No predictions yet.</p>
            ) : (
              <div className="space-y-2 px-4 py-3">
                {intelligence.predictions.slice(0, 3).map((prediction) => (
                  <div key={prediction.id} className="flex items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-1.5">
                      <DirectionBadge direction={prediction.direction} />
                      <ImpactBadge impact={prediction.impact_category} />
                    </div>
                    <span className="text-[10px] text-muted">
                      {prediction.horizon_days}d · {prediction.model_name}
                    </span>
                  </div>
                ))}
                <p className="pt-1 text-[10px] text-muted">
                  {formatCompact(intelligence.predictions.length)} stored snapshots · {formatNumber(intelligence.events.length)} events
                </p>
              </div>
            )}
          </Section>
        </div>
      </div>
    </div>
  );
}
