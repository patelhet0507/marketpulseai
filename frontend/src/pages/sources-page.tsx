import { Database, Play, RefreshCw, ToggleLeft, ToggleRight } from "lucide-react";
import { useState } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/useApi";
import { ApiError, api } from "@/lib/api";
import type { IngestResult, Source, SourceRun } from "@/lib/types";
import { formatDateTime, relativeTime, titleCase } from "@/lib/utils";
import { RELIABILITY_LABELS } from "@/lib/constants";

interface ProviderConfigEntry {
  configured: boolean;
  reason: string;
  required_env: string;
  format?: string;
  documentation?: string;
}

interface ConnectorCatalog {
  connectors: Array<{
    key: string;
    display_name: string;
    capabilities: Record<string, unknown>;
    default_reliability: string;
  }>;
  provider_flags: Record<string, boolean>;
  configuration?: Record<string, ProviderConfigEntry>;
  note: string;
}

function reliabilityVariant(level: string) {
  if (level === "A") return "bull" as const;
  if (level === "B") return "info" as const;
  if (level === "C") return "warn" as const;
  return "outline" as const;
}

export default function SourcesPage() {
  const [category, setCategory] = useState("");
  const [query, setQuery] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [runningAll, setRunningAll] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: sources, loading, error, refetch } = useApi(() => api.get<Source[]>("/sources"), []);
  const { data: catalog } = useApi(() => api.get<ConnectorCatalog>("/sources/catalog"), []);

  const filtered = (sources ?? []).filter((source) => {
    if (category && source.category !== category) return false;
    if (query) {
      const needle = query.toLowerCase();
      return source.name.toLowerCase().includes(needle) || source.key.toLowerCase().includes(needle);
    }
    return true;
  });
  const categories = [...new Set((sources ?? []).map((source) => source.category))].sort();

  const runAll = async () => {
    setRunningAll(true);
    setMessage(null);
    setActionError(null);
    try {
      const result = await api.post<IngestResult>("/ingestion/run", { since_hours: 24, max_documents_per_source: 50 });
      setMessage(
        `Ingestion finished: ${result.documents_ingested} documents, ${result.events_created} new events, data mode ${result.data_mode}.` +
          (result.errors.length ? ` First errors: ${result.errors.slice(0, 2).join(" | ")}` : ""),
      );
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setRunningAll(false);
    }
  };

  const toggleSource = async (source: Source) => {
    setBusyId(source.id);
    setActionError(null);
    try {
      await api.patch(`/sources/${source.id}`, { enabled: !source.enabled });
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusyId(null);
    }
  };

  const runSource = async (source: Source) => {
    setBusyId(source.id);
    setMessage(null);
    setActionError(null);
    try {
      const run = await api.post<SourceRun>(`/sources/${source.id}/run?since_hours=24&limit=25`);
      setMessage(
        `${source.name}: ${run.status} · found ${run.documents_found}, ingested ${run.documents_ingested}, duplicates ${run.duplicates}, errors ${run.errors}` +
          (run.error_message ? ` · ${run.error_message}` : ""),
      );
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Provider registry"
        title="Source Management"
        description="Every connector declares what it can actually provide. Disabled or unconfigured sources are shown as such - coverage is never claimed without a working integration."
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={refetch}>
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </Button>
            <Button size="sm" onClick={runAll} disabled={runningAll}>
              <Play className="h-3.5 w-3.5" /> {runningAll ? "Collecting…" : "Run all enabled"}
            </Button>
          </>
        }
      />

      {message ? <div className="rounded-lg border border-bull/20 bg-bull/5 px-3.5 py-2 text-xs text-bull">{message}</div> : null}
      {actionError ? <ErrorState message={actionError} /> : null}

      <Card className="flex flex-wrap items-center gap-2 p-3">
        <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Filter by name or key" aria-label="Filter sources by name or key" className="max-w-xs" />
        <Select value={category} aria-label="Filter sources by category" onChange={(e) => setCategory(e.target.value)} className="w-auto">
          <option value="">All categories</option>
          {categories.map((item) => (
            <option key={item} value={item}>{titleCase(item)}</option>
          ))}
        </Select>
        <div className="ml-auto flex flex-wrap gap-1">
          {Object.entries(catalog?.provider_flags ?? {}).map(([key, enabled]) => (
            <Badge key={key} variant={enabled ? "bull" : "outline"}>
              {key.replace(/_/g, " ")} {enabled ? "on" : "off"}
            </Badge>
          ))}
        </div>
      </Card>

      {error ? (
        <ErrorState message={error} onRetry={refetch} />
      ) : loading ? (
        <div className="space-y-2">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-24" />)}</div>
      ) : filtered.length === 0 ? (
        <Card><EmptyState title="No sources match" description="Adjust filters or seed the source registry." icon={<Database className="h-5 w-5" />} /></Card>
      ) : (
        <div className="space-y-2">
          {filtered.map((source) => {
            const capabilities = source.capabilities ?? {};
            const feedUrl = typeof source.config.feed_url === "string" ? source.config.feed_url : null;
            const reason = typeof source.config.reason === "string" ? source.config.reason : null;
            const verification = typeof source.config.verification_note === "string" ? source.config.verification_note : null;
            return (
              <Card key={source.id} className="p-3.5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <p className="text-sm font-medium">{source.name}</p>
                      <Badge variant="outline">{titleCase(source.category)}</Badge>
                      <Badge variant={reliabilityVariant(source.reliability_level)} title={RELIABILITY_LABELS[source.reliability_level]}>
                        reliability {source.reliability_level}
                      </Badge>
                      {source.country ? <Badge variant="outline">{source.country}</Badge> : null}
                      {capabilities.delayed && !capabilities.realtime ? <Badge variant="info">delayed</Badge> : null}
                      {capabilities.announcements_only ? <Badge variant="warn">announcements only</Badge> : null}
                      {capabilities.restricted ? <Badge variant="outline">restricted</Badge> : null}
                      {capabilities.requires_auth ? <Badge variant="outline">auth required</Badge> : null}
                    </div>
                    <p className="mono mt-1 text-[10px] text-muted">{source.key} · connector {source.connector} · poll {source.polling_interval_seconds}s</p>
                    {feedUrl ? (
                      <a href={feedUrl} target="_blank" rel="noreferrer noopener" className="mt-1 block truncate text-[10px] text-accent hover:underline">
                        {feedUrl}
                      </a>
                    ) : null}
                    {reason ? <p className="mt-1 text-[10px] text-warn/90">{reason}</p> : null}
                    {verification ? <p className="mt-1 text-[10px] text-warn/90">{verification}</p> : null}
                    <p className="mt-1 text-[10px] text-muted">
                      Last success {relativeTime(source.last_success_at)} · last error {relativeTime(source.last_error_at)}
                      {source.last_error ? <span className="text-bear/80"> · {source.last_error.slice(0, 160)}</span> : null}
                    </p>
                    {Object.keys(source.rate_limit ?? {}).length > 0 ? (
                      <p className="mt-1 text-[10px] text-muted">
                        Rate limits: {JSON.stringify(source.rate_limit)}
                      </p>
                    ) : null}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <Badge variant={source.enabled ? "bull" : "outline"}>{source.enabled ? "enabled" : "disabled"}</Badge>
                    <Button
                      variant="ghost"
                      size="icon"
                      title={source.enabled ? "Disable source" : "Enable source"}
                      disabled={busyId === source.id}
                      onClick={() => toggleSource(source)}
                    >
                      {source.enabled ? <ToggleRight className="h-5 w-5 text-bull" /> : <ToggleLeft className="h-5 w-5 text-muted" />}
                    </Button>
                    <Button variant="secondary" size="sm" disabled={busyId === source.id || !source.enabled} onClick={() => runSource(source)}>
                      <Play className="h-3.5 w-3.5" /> {busyId === source.id ? "Running…" : "Run now"}
                    </Button>
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <Section
        title="Provider configuration"
        description="Presence of credentials only - secret values are never returned by the API."
      >
        <div className="grid gap-2 p-4 sm:grid-cols-2 xl:grid-cols-3">
          {Object.entries(catalog?.configuration ?? {}).map(([key, entry]) => (
            <div key={key} className="rounded-lg border border-line bg-panel2 px-3 py-2">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-medium">{titleCase(key)}</p>
                <Badge variant={entry.configured ? "bull" : "outline"}>
                  {entry.configured ? "configured" : "not configured"}
                </Badge>
              </div>
              <p className="mt-1 text-[10px] leading-4 text-muted">{entry.reason}</p>
              <p className="mono mt-0.5 text-[9px] text-muted/70">{entry.required_env}</p>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Connector adapters" description="The interface every provider implements: fetch, normalize, validate, deduplicate, health, rate-limit status.">
        <div className="grid gap-2 p-4 sm:grid-cols-2 xl:grid-cols-3">
          {(catalog?.connectors ?? []).map((connector) => (
            <div key={connector.key} className="rounded-lg border border-line bg-panel2 px-3 py-2">
              <p className="text-xs font-medium">{connector.display_name}</p>
              <p className="mono text-[10px] text-muted">{connector.key} · default reliability {connector.default_reliability}</p>
              <p className="mt-1 text-[10px] leading-4 text-muted">{String(connector.capabilities.notes ?? "")}</p>
            </div>
          ))}
        </div>
      </Section>
    </div>
  );
}
