import { ArrowDownRight, ArrowUpRight, FileUp, Globe2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { ApiError, api } from "@/lib/api";
import type { Exchange, ImportReport, Instrument, MarketCoverage, MarketIndex } from "@/lib/types";
import { formatChangePct, formatDateTime, formatNumber, relativeTime, titleCase } from "@/lib/utils";

function providerStateVariant(state: string) {
  if (state === "FAILED_LAST_ATTEMPT") return "critical" as const;
  if (state === "REQUIRES_AUTHORIZATION" || state === "DISABLED") return "warn" as const;
  if (state === "OPT_IN_ENABLED_NOT_PROBED") return "info" as const;
  return "outline" as const;
}

function capabilityVariant(value: unknown) {
  const text = String(value ?? "").toLowerCase();
  if (text.includes("available")) return "bull" as const;
  if (text.includes("delayed") || text.includes("optional")) return "info" as const;
  if (text.includes("restricted")) return "warn" as const;
  return "outline" as const;
}

export default function MarketsPage() {
  const [exchangeFilter, setExchangeFilter] = useState("");
  const [query, setQuery] = useState("");
  const { data: indices, loading: indicesLoading, error: indicesError, refetch } = useApi(
    () => api.get<MarketIndex[]>("/markets/indices"),
    [],
  );
  const { data: exchanges } = useApi(() => api.get<Exchange[]>("/exchanges"), []);
  const { data: instruments, loading: instrumentsLoading } = useApi(
    () => api.get<Instrument[]>("/instruments?limit=300"),
    [],
  );
  const { data: coverage, loading: coverageLoading, error: coverageError } = useApi(
    () => api.get<MarketCoverage>("/markets/coverage"),
    [],
  );
  const [calendarFile, setCalendarFile] = useState<File | null>(null);
  const [calendarBusy, setCalendarBusy] = useState(false);
  const [calendarReport, setCalendarReport] = useState<ImportReport | null>(null);
  const [calendarError, setCalendarError] = useState<string | null>(null);

  const runCalendarImport = async (preview: boolean) => {
    if (!calendarFile) return;
    setCalendarBusy(true);
    setCalendarError(null);
    setCalendarReport(null);
    try {
      const csv = await calendarFile.text();
      const path = preview ? "/markets/calendars/import/preview" : "/markets/calendars/import";
      const report = await api.post<ImportReport>(path, { csv, update_existing: false });
      setCalendarReport(report);
    } catch (err) {
      setCalendarError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setCalendarBusy(false);
    }
  };

  const filtered = (instruments ?? []).filter((instrument) => {
    if (exchangeFilter && instrument.exchange_code !== exchangeFilter) return false;
    if (query) {
      const needle = query.toLowerCase();
      if (
        !instrument.ticker.toLowerCase().includes(needle) &&
        !instrument.name.toLowerCase().includes(needle)
      )
        return false;
    }
    return true;
  });

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Market map"
        title="Global Markets"
        description="Index snapshots from stored price bars, plus the exchange capability registry. Delayed or restricted data is labelled - never presented as real-time."
      />

      <Section
        title="Stored market coverage"
        description={
          coverage
            ? `${coverage.note} Stale means older than ${coverage.stale_after_days} days. Generated ${formatDateTime(coverage.generated_at)}.`
            : "Actual stored instruments and daily bars per exchange. This endpoint never probes providers live."
        }
      >
        {coverageError ? (
          <ErrorState message={coverageError} />
        ) : coverageLoading || !coverage ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-8" />
            ))}
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Exchange</TableHead>
                <TableHead>Timezone / CCY</TableHead>
                <TableHead>Instruments</TableHead>
                <TableHead>Real w/ prices</TableHead>
                <TableHead>Missing real</TableHead>
                <TableHead>Stale real</TableHead>
                <TableHead>Latest real price</TableHead>
                <TableHead>Demo w/ prices</TableHead>
                <TableHead>Provider mix (stored bars)</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {coverage.exchanges.map((row) => (
                <TableRow key={row.exchange_id}>
                  <TableCell>
                    <span className="mono text-xs font-medium">{row.code}</span>
                    <p className="text-[10px] text-muted">{row.name} · {row.country}</p>
                    <p className="text-[10px] text-muted">{row.prices_capability}</p>
                  </TableCell>
                  <TableCell className="text-[10px] text-muted">
                    {row.timezone}
                    <span className="block">{row.currency}</span>
                  </TableCell>
                  <TableCell className="mono text-xs">{row.active_instruments}</TableCell>
                  <TableCell className="mono text-xs">{row.real_instruments_with_prices}</TableCell>
                  <TableCell className="mono text-xs">{row.missing_real_price_data}</TableCell>
                  <TableCell className="mono text-xs">{row.stale_real_instruments}</TableCell>
                  <TableCell className="text-[10px] text-muted">
                    {row.latest_real_price_at ? (
                      <>
                        {formatDateTime(row.latest_real_price_at)}
                        <span className="block">{relativeTime(row.latest_real_price_at)}</span>
                      </>
                    ) : (
                      <Badge variant="outline">unavailable</Badge>
                    )}
                  </TableCell>
                  <TableCell className="text-xs">
                    {row.demo_instruments_with_prices > 0 ? (
                      <Badge variant="demo">demo · {row.demo_instruments_with_prices}</Badge>
                    ) : (
                      <span className="text-muted">0</span>
                    )}
                    {row.latest_demo_price_at ? (
                      <span className="block text-[10px] text-muted">{relativeTime(row.latest_demo_price_at)}</span>
                    ) : null}
                  </TableCell>
                  <TableCell className="max-w-[220px] text-[10px] text-muted">
                    {Object.entries(row.provider_mix).map(([name, count]) => `${name}:${count}`).join(", ") || "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>

      <Section title="Price providers" description="Declared capabilities and the last recorded attempt. States such as DISABLED or REQUIRES_AUTHORIZATION mean no live data is being fetched.">
        {coverageLoading || !coverage ? (
          <div className="grid gap-2 p-4 sm:grid-cols-2">
            {Array.from({ length: 2 }).map((_, i) => (
              <Skeleton key={i} className="h-24" />
            ))}
          </div>
        ) : (
          <div className="grid gap-2 p-3 sm:grid-cols-2">
            {coverage.price_providers.map((provider) => (
              <Card key={provider.key} className="space-y-1.5 px-3.5 py-3">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-medium">{provider.display_name}</p>
                  <Badge variant={providerStateVariant(provider.state)}>{provider.state}</Badge>
                </div>
                <p className="text-[10px] text-muted">
                  {provider.realtime ? "real-time claimed" : "not real-time"} · {provider.delayed ? "delayed" : "no delayed feed"} ·{" "}
                  {provider.historical ? "historical" : "no historical"} · {provider.access_type}
                  {provider.rate_limit_per_minute != null ? ` · limit ${provider.rate_limit_per_minute}/min` : " · rate limit unpublished"}
                </p>
                <p className="text-[10px] text-muted">
                  Exchanges: {provider.supported_exchanges.join(", ") || "—"} · Assets: {provider.supported_asset_types.join(", ") || "—"}
                </p>
                <p className="text-[10px] leading-4 text-muted">{provider.licensing_note}</p>
                <p className="text-[10px] leading-4 text-muted">{provider.freshness_note} {provider.rate_limit_note}</p>
                <p className="text-[10px] text-muted">
                  Last attempt: {provider.last_attempt_at ? `${relativeTime(provider.last_attempt_at)} (${provider.last_status ?? "unknown"})` : "never recorded"}
                  {provider.last_success_at ? ` · last success ${relativeTime(provider.last_success_at)}` : ""}
                </p>
                {provider.last_error ? <p className="truncate text-[10px] text-bear/80" title={provider.last_error}>{provider.last_error}</p> : null}
                <p className="text-[10px] leading-4 text-muted">{provider.notes}</p>
              </Card>
            ))}
          </div>
        )}
      </Section>

      <Section
        title="Exchange calendar import (CSV)"
        description="Explicit sessions only - holidays are never generated. Trading rows need exchange-local open_time and close_time; calendar_source is operator-supplied metadata, not independently verified."
      >
        <div className="space-y-2 p-3">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={(event) => setCalendarFile(event.target.files?.[0] ?? null)}
              className="text-[10px] text-muted file:mr-2 file:rounded-md file:border file:border-line file:bg-panel2 file:px-2 file:py-1 file:text-[10px] file:text-ink"
              aria-label="Exchange calendar CSV file"
            />
            <Button size="sm" variant="secondary" disabled={!calendarFile || calendarBusy} onClick={() => runCalendarImport(true)}>
              Preview
            </Button>
            <Button size="sm" variant="secondary" disabled={!calendarFile || calendarBusy} onClick={() => runCalendarImport(false)}>
              <FileUp className="h-3.5 w-3.5" /> {calendarBusy ? "Working…" : "Import calendar"}
            </Button>
          </div>
          <p className="text-[10px] text-muted">
            Columns: exchange,date,is_trading_day,open_time,close_time,is_early_close,holiday_name,calendar_source,note
          </p>
          {calendarError ? <p className="text-[10px] text-bear">{calendarError}</p> : null}
          {calendarReport ? (
            <div className="rounded-md border border-line bg-panel2 px-2.5 py-2 text-[10px] text-muted">
              <span className="text-bull">{calendarReport.preview ? "Preview (nothing written)" : "Imported"}</span> ·{" "}
              {calendarReport.imported} new · {calendarReport.updated} updated · {calendarReport.skipped} skipped ·{" "}
              {calendarReport.conflicts} conflicts · {calendarReport.rows} rows
              {calendarReport.errors.slice(0, 3).map((rowError) => <p key={rowError} className="text-bear/80">{rowError}</p>)}
              {calendarReport.warnings.slice(0, 3).map((warning) => <p key={warning} className="text-warn/80">{warning}</p>)}
            </div>
          ) : null}
        </div>
      </Section>

      <Section title="Index snapshot" description="Only indices with configured instruments are shown.">
        {indicesError ? (
          <ErrorState message={indicesError} onRetry={refetch} />
        ) : indicesLoading ? (
          <div className="grid grid-cols-2 gap-3 p-4 sm:grid-cols-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-20" />
            ))}
          </div>
        ) : !indices || indices.length === 0 ? (
          <EmptyState title="No index instruments" description="Seed the instrument universe to see index cards." />
        ) : (
          <div className="grid grid-cols-2 gap-3 p-4 sm:grid-cols-3 xl:grid-cols-5">
            {indices.map((index) => {
              const up = (index.change_pct ?? 0) >= 0;
              return (
                <Card key={index.code} className="px-3.5 py-3">
                  <div className="flex items-center justify-between gap-2">
                    <p className="truncate text-[11px] font-medium">{index.name}</p>
                    {index.is_synthetic ? <Badge variant="demo">demo</Badge> : null}
                  </div>
                  <div className="mt-1 flex items-baseline justify-between">
                    <span className="mono text-lg font-semibold">{formatNumber(index.last)}</span>
                    {index.change_pct != null ? (
                      <span className={`mono flex items-center text-[11px] ${up ? "text-bull" : "text-bear"}`}>
                        {up ? <ArrowUpRight className="h-3 w-3" /> : <ArrowDownRight className="h-3 w-3" />}
                        {formatChangePct(index.change_pct)}
                      </span>
                    ) : null}
                  </div>
                  <p className="truncate text-[9px] text-muted">
                    {index.country} · {index.source}
                  </p>
                </Card>
              );
            })}
          </div>
        )}
      </Section>

      <Section title="Exchange capability registry" description="What each exchange integration can actually provide today.">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Exchange</TableHead>
              <TableHead>Country</TableHead>
              <TableHead>Timezone</TableHead>
              <TableHead>Disclosures</TableHead>
              <TableHead>Prices</TableHead>
              <TableHead>Notes</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {(exchanges ?? []).map((exchange) => (
              <TableRow key={exchange.id}>
                <TableCell>
                  <span className="mono text-xs font-medium">{exchange.code}</span>
                  <p className="text-[10px] text-muted">{exchange.name}</p>
                </TableCell>
                <TableCell className="text-xs">{exchange.country}</TableCell>
                <TableCell className="text-[10px] text-muted">{exchange.timezone}</TableCell>
                <TableCell>
                  <Badge variant={capabilityVariant(exchange.capabilities.disclosures)}>
                    {String(exchange.capabilities.disclosures ?? "n/a")}
                  </Badge>
                </TableCell>
                <TableCell>
                  <Badge variant={capabilityVariant(exchange.capabilities.prices)}>
                    {String(exchange.capabilities.prices ?? "n/a")}
                  </Badge>
                </TableCell>
                <TableCell className="max-w-md text-[10px] leading-4 text-muted">
                  {String(exchange.capabilities.notes ?? "—")}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Section>

      <Section
        title="Instrument universe"
        description="Starter universe plus anything you import. The watchlist is a filter, not the limit of monitoring."
        action={
          <div className="flex gap-2">
            <Input
              aria-label="Filter instruments by ticker or name"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter ticker/name"
              className="h-8 w-40 text-xs"
            />
            <Select value={exchangeFilter} aria-label="Filter instruments by exchange" onChange={(e) => setExchangeFilter(e.target.value)} className="h-8 w-auto text-xs">
              <option value="">All exchanges</option>
              {(exchanges ?? []).map((exchange) => (
                <option key={exchange.id} value={exchange.code}>
                  {exchange.code}
                </option>
              ))}
            </Select>
          </div>
        }
      >
        {instrumentsLoading ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 6 }).map((_, i) => (
              <Skeleton key={i} className="h-8" />
            ))}
          </div>
        ) : filtered.length === 0 ? (
          <EmptyState title="No instruments match" description="Adjust filters or import an exchange symbol master." />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Ticker</TableHead>
                <TableHead>Company</TableHead>
                <TableHead>Exchange</TableHead>
                <TableHead>Sector</TableHead>
                <TableHead>Country</TableHead>
                <TableHead>Currency</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.slice(0, 150).map((instrument) => (
                <TableRow key={instrument.id}>
                  <TableCell>
                    <Link to={`/stocks/${instrument.id}`} className="mono text-xs font-medium text-accent hover:underline">
                      {instrument.ticker}
                    </Link>
                  </TableCell>
                  <TableCell className="max-w-[260px] truncate text-xs">{instrument.name}</TableCell>
                  <TableCell className="text-xs">{instrument.exchange_code ?? "—"}</TableCell>
                  <TableCell className="text-xs text-muted">{instrument.sector ?? "—"}</TableCell>
                  <TableCell className="text-xs">{instrument.country ?? "—"}</TableCell>
                  <TableCell className="text-xs text-muted">{instrument.currency ?? "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        <p className="border-t border-line/60 px-4 py-2 text-[10px] text-muted">
          Showing {Math.min(filtered.length, 150)} of {filtered.length} loaded instruments.
        </p>
      </Section>
    </div>
  );
}
