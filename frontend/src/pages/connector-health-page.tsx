import { Activity, AlertTriangle, Clock, DatabaseZap, RefreshCw, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { StatCard } from "@/components/common/stat-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { SegmentedTabs } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { api } from "@/lib/api";
import type { ConnectorHealthSummary, MarketDataQualitySummary } from "@/lib/types";
import { formatDateTime, relativeTime, titleCase } from "@/lib/utils";

function humanDuration(seconds?: number | null): string {
  if (seconds == null) return "—";
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) return `${(seconds / 3600).toFixed(1)}h`;
  return `${(seconds / 86400).toFixed(1)}d`;
}

function availabilityVariant(value: string) {
  if (value === "AVAILABLE") return "bull" as const;
  if (value === "NOT_CONFIGURED") return "warn" as const;
  if (value === "RESTRICTED") return "info" as const;
  return "outline" as const;
}

function statusVariant(value: string) {
  if (value === "healthy") return "bull" as const;
  if (value === "failing") return "bear" as const;
  if (["rate_limited", "backoff", "stale", "degraded"].includes(value)) return "warn" as const;
  return "outline" as const;
}

export default function ConnectorHealthPage() {
  const [statusFilter, setStatusFilter] = useState("all");
  const { data, loading, error, refetch } = useApi(
    () => api.get<ConnectorHealthSummary>("/sources/health"),
    [],
  );
  const { data: quality, refetch: refetchQuality } = useApi(
    () => api.get<MarketDataQualitySummary>("/data-quality/summary"),
    [],
  );

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-64" />
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-20" />)}</div>
        <Skeleton className="h-72" />
      </div>
    );
  }
  if (error) return <ErrorState message={error} onRetry={refetch} />;
  if (!data) return <EmptyState title="No health data" />;

  const counts: Record<string, number> = {};
  for (const source of data.sources) counts[source.status] = (counts[source.status] ?? 0) + 1;
  const filtered = statusFilter === "all" ? data.sources : data.sources.filter((s) => s.status === statusFilter);

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Connector observability"
        title="Connector Health"
        description="Collection status, availability, delays, errors and rate-limit pressure per source. Nothing is marked healthy without a recent successful ingestion."
        actions={
          <Button variant="secondary" size="sm" onClick={() => { refetch(); refetchQuality(); }}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        }
      />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
        <StatCard label="Active" value={data.active_connectors} tone="bull" icon={<Activity className="h-4 w-4" />} />
        <StatCard label="Failing" value={data.failed_connectors} tone="bear" icon={<AlertTriangle className="h-4 w-4" />} />
        <StatCard label="Rate-limited / backoff" value={`${data.rate_limited_connectors}/${data.backoff_connectors}`} tone="warn" />
        <StatCard label="Documents · 24h" value={data.documents_24h} hint={`${data.records_accepted_24h} accepted · ${data.records_rejected_24h} rejected`} />
        <StatCard label="Open price issues" value={quality?.open_issues ?? 0} tone="warn" icon={<ShieldAlert className="h-4 w-4" />} />
        <StatCard label="Auth errors · 24h" value={data.auth_errors_24h} tone="warn" />
      </div>

      <div className="flex flex-wrap items-center gap-2 text-[10px]">
        <Badge variant="bull">available · {data.sources_available}</Badge>
        <Badge variant="warn">not configured · {data.sources_not_configured}</Badge>
        <Badge variant="info">restricted · {data.sources_restricted}</Badge>
        <Badge variant="outline">unavailable · {data.sources_unavailable}</Badge>
        <span className="ml-auto inline-flex items-center gap-1 text-muted"><Clock className="h-3 w-3" /> Last collection {relativeTime(data.last_collection_at)}</span>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {data.data_delay_notes.map((note) => <Badge key={note} variant="info">{note}</Badge>)}
      </div>

      <Section
        title="Provider status"
        description="availability = configuration; status = runtime outcome. Recent 200 polls that received records count as healthy even when all were duplicates (EMPTY); zero-response polls stay degraded."
        action={
          <SegmentedTabs
            value={statusFilter}
            onChange={setStatusFilter}
            options={[
              { value: "all", label: "All", count: data.sources.length },
              ...["healthy", "degraded", "failing", "rate_limited", "backoff", "stale", "unconfigured", "disabled"].map((status) => ({
                value: status,
                label: titleCase(status),
                count: counts[status] ?? 0,
              })),
            ]}
          />
        }
      >
        {filtered.length === 0 ? (
          <EmptyState title="No sources in this state" />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Source</TableHead>
                <TableHead>Availability</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Last attempt</TableHead>
                <TableHead>HTTP / outcome</TableHead>
                <TableHead className="text-right">Recv / acc / rej</TableHead>
                <TableHead className="text-right">Freshness</TableHead>
                <TableHead>Last error</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map((source) => (
                <TableRow key={source.source_id}>
                  <TableCell>
                    <p className="text-xs font-medium">{source.name}</p>
                    <p className="mono text-[10px] text-muted">{source.key} · {source.connector}</p>
                  </TableCell>
                  <TableCell>
                    <Badge variant={availabilityVariant(source.availability)}>{source.availability}</Badge>
                    {source.availability !== "AVAILABLE" ? (
                      <p className="mt-0.5 max-w-[200px] text-[9px] leading-3 text-muted">{source.availability_reason}</p>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    <Badge variant={statusVariant(source.status)}>{source.status}</Badge>
                    {source.consecutive_failures > 0 ? (
                      <p className="mt-0.5 text-[9px] text-bear">{source.consecutive_failures} consecutive failure(s)</p>
                    ) : null}
                    {source.backoff_until ? <p className="text-[9px] text-warn">backoff until {formatDateTime(source.backoff_until)}</p> : null}
                  </TableCell>
                  <TableCell className="text-[10px] text-muted">{relativeTime(source.last_attempt_at)}</TableCell>
                  <TableCell className="text-[10px]">
                    <span className="mono">{source.last_http_status ?? "—"}</span>
                    <span className="ml-1 text-muted">{source.last_outcome ?? "never run"}</span>
                  </TableCell>
                  <TableCell className="mono text-right text-[10px]">
                    {source.records_received_24h} / {source.records_accepted_24h} / {source.records_rejected_24h}
                  </TableCell>
                  <TableCell className="mono text-right text-[10px]">{humanDuration(source.freshness_seconds)}</TableCell>
                  <TableCell className="max-w-[220px] truncate text-[10px] text-bear/80" title={source.last_error ?? ""}>
                    {source.last_error ?? "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>

      <Section
        title="Market data quality"
        description={`OHLCV validation over stored bars. Stale after ${quality?.stale_after_days ?? "?"} days. Synthetic and suspect bars are counted, never silently deleted.`}
        action={<Badge variant="outline"><DatabaseZap className="h-3 w-3" /> latest bar {relativeTime(quality?.latest_bar_at)}</Badge>}
      >
        {!quality ? (
          <div className="p-4"><Skeleton className="h-32" /></div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-2 border-b border-line/60 p-3 sm:grid-cols-3 xl:grid-cols-6">
              {[
                ["Instruments with data", `${quality.instruments_with_data}/${quality.instruments_total}`],
                ["Stale instruments", quality.instruments_stale],
                ["Suspect bars", quality.suspect_bars],
                ["Synthetic bars", quality.synthetic_bars],
                ["Open issues", quality.open_issues],
                ["Providers", Object.keys(quality.provider_mix).length],
              ].map(([label, value]) => (
                <div key={String(label)} className="rounded-lg border border-line bg-panel2 px-3 py-2">
                  <p className="text-[9px] uppercase tracking-wider text-muted">{label}</p>
                  <p className="mono mt-0.5 text-sm font-semibold">{value}</p>
                </div>
              ))}
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Instrument</TableHead>
                  <TableHead className="text-right">Bars</TableHead>
                  <TableHead>Last bar</TableHead>
                  <TableHead className="text-right">Freshness</TableHead>
                  <TableHead>Stale</TableHead>
                  <TableHead className="text-right">Missing b-days</TableHead>
                  <TableHead className="text-right">Suspect</TableHead>
                  <TableHead className="text-right">Synthetic</TableHead>
                  <TableHead className="text-right">Issues</TableHead>
                  <TableHead>Sources</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {quality.instruments.filter((item) => item.bars > 0).map((item) => (
                  <TableRow key={item.instrument_id}>
                    <TableCell className="mono text-xs">{item.ticker} <span className="text-muted">{item.exchange}</span></TableCell>
                    <TableCell className="mono text-right text-xs">{item.bars}</TableCell>
                    <TableCell className="text-[10px] text-muted">{formatDateTime(item.last_bar_at)}</TableCell>
                    <TableCell className="mono text-right text-[10px]">{humanDuration(item.freshness_seconds)}</TableCell>
                    <TableCell><Badge variant={item.stale ? "warn" : "bull"}>{item.stale ? "STALE" : "fresh"}</Badge></TableCell>
                    <TableCell className="mono text-right text-xs">{item.missing_business_days}</TableCell>
                    <TableCell className="mono text-right text-xs">{item.suspect_bars}</TableCell>
                    <TableCell className="mono text-right text-xs text-warn">{item.synthetic_bars || "—"}</TableCell>
                    <TableCell className="mono text-right text-xs">{item.open_issues || "—"}</TableCell>
                    <TableCell className="max-w-[160px] truncate text-[10px] text-muted">{Object.entries(item.sources ?? {}).map(([s, c]) => `${s}:${c}`).join(", ")}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </>
        )}
      </Section>
    </div>
  );
}
