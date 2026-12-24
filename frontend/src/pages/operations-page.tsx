import { Activity, AlertTriangle, CheckCircle2, Clock, Database, RefreshCw, Server, ShieldAlert, Users } from "lucide-react";
import { useState } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { StatCard } from "@/components/common/stat-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { ApiError, api } from "@/lib/api";
import type { HealthState, OperationsHealth } from "@/lib/types";
import { formatDateTime, relativeTime } from "@/lib/utils";

function stateVariant(state: HealthState) {
  if (state === "HEALTHY") return "bull" as const;
  if (state === "DEGRADED") return "warn" as const;
  return "bear" as const;
}

function statusVariant(status: string) {
  if (["success", "healthy"].includes(status)) return "bull" as const;
  if (["failed", "timeout", "critical", "failing", "rate_limited"].includes(status)) return "bear" as const;
  if (["retry_scheduled", "running", "warning", "backoff", "stale", "degraded", "unconfigured"].includes(status)) return "warn" as const;
  return "outline" as const;
}

export default function OperationsPage() {
  const [actionError, setActionError] = useState<string | null>(null);
  const { data, loading, error, refetch } = useApi(
    () => api.get<OperationsHealth>("/health/status"),
    [],
  );

  const runAction = async (action: () => Promise<unknown>) => {
    setActionError(null);
    try {
      await action();
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    }
  };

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
  if (!data) return <EmptyState title="No operational data" />;

  const components = Object.values(data.components);
  const providers = data.provider_summary.sources ?? [];
  const worker = data.worker_availability;
  const scheduler = data.scheduler_status;

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Operational reliability"
        title="Operations"
        description="Live component health, scheduled job executions, worker availability, data freshness and in-app alerts. Colab runtimes are pull-based and never assumed always-on."
        actions={
          <Button variant="secondary" size="sm" onClick={() => refetch()}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        }
      />

      {actionError ? <ErrorState message={actionError} /> : null}

      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-panel2 px-4 py-3">
        <span className="text-xs text-muted">Overall state</span>
        <Badge variant={stateVariant(data.state)}>{data.state}</Badge>
        <span className="ml-auto text-[10px] text-muted">
          Checked {formatDateTime(data.timestamp)} · last successful ingestion {relativeTime(data.last_successful_ingestion)}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
        {components.map((component) => (
          <StatCard
            key={component.name}
            label={component.name.replaceAll("_", " ")}
            value={component.state}
            tone={component.state === "HEALTHY" ? "bull" : component.state === "DEGRADED" ? "warn" : "bear"}
            hint={component.detail}
            icon={component.name === "api" ? <Server className="h-4 w-4" /> : component.name === "database" ? <Database className="h-4 w-4" /> : <Activity className="h-4 w-4" />}
          />
        ))}
      </div>

      <Section title="Provider health" description="Stored provider outcomes and configuration state; no live probe is triggered by this dashboard.">
        {providers.length === 0 ? (
          <EmptyState title="No provider records configured" />
        ) : (
          <Table>
            <TableHeader><TableRow><TableHead>Provider</TableHead><TableHead>Availability</TableHead><TableHead>Status</TableHead><TableHead>Last success</TableHead><TableHead className="text-right">Failures</TableHead><TableHead className="text-right">Accepted / rejected (24h)</TableHead></TableRow></TableHeader>
            <TableBody>
              {providers.map((provider) => (
                <TableRow key={provider.source_id}>
                  <TableCell><span className="font-medium">{provider.name}</span><span className="ml-2 mono text-[10px] text-muted">{provider.key}</span></TableCell>
                  <TableCell><Badge variant={provider.enabled && provider.availability === "AVAILABLE" ? "bull" : "outline"}>{provider.enabled ? provider.availability : "DISABLED"}</Badge></TableCell>
                  <TableCell><Badge variant={statusVariant(provider.status)}>{provider.status}</Badge></TableCell>
                  <TableCell className="text-[10px] text-muted">{relativeTime(provider.last_success_at)}</TableCell>
                  <TableCell className="mono text-right">{provider.consecutive_failures}</TableCell>
                  <TableCell className="mono text-right">{provider.records_accepted_24h} / {provider.records_rejected_24h}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>

      <div className="grid gap-4 xl:grid-cols-3">
        <Section title="Scheduler" description="UTC intervals, misfire policy and DB lease duplicate protection.">
          <div className="space-y-2 p-3 text-xs">
            <div className="flex items-center justify-between"><span className="text-muted">Enabled</span><span>{String(scheduler.enabled ?? "—")}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Running</span><Badge variant={scheduler.running ? "bull" : "outline"}>{String(scheduler.running ?? false)}</Badge></div>
            <div className="flex items-center justify-between"><span className="text-muted">Lease owner</span><span className="mono text-[10px]">{String(scheduler.lease_owner ?? "none")}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Duplicate protection</span><span>{String(scheduler.duplicate_protection ?? false)}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Stale jobs recovered</span><span>{String(scheduler.stale_recovered ?? 0)}</span></div>
            <p className="text-[10px] text-muted">
              max_instances=1 · coalesce · misfire_grace_time=300s · timezone=UTC
            </p>
          </div>
        </Section>

        <Section title="Colab workers" description="Heartbeat-based availability; no assumption of continuous execution.">
          <div className="space-y-2 p-3 text-xs">
            <div className="flex items-center justify-between"><span className="text-muted">Online / total</span><span>{String(worker.online_workers ?? 0)} / {String(worker.total_workers ?? 0)}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Pending / running jobs</span><span>{String(worker.pending_jobs ?? 0)} / {String(worker.running_jobs ?? 0)}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Expired leases</span><Badge variant={Number(worker.expired_leases ?? 0) > 0 ? "bear" : "bull"}>{String(worker.expired_leases ?? 0)}</Badge></div>
            <div className="flex items-center justify-between"><span className="text-muted">Failed jobs (1h)</span><span>{String(worker.failed_jobs_1h ?? 0)}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Completed experiments</span><span>{String(worker.completed_experiments ?? 0)}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Last heartbeat</span><span>{relativeTime(worker.last_heartbeat as string | null)}</span></div>
            <p className="text-[10px] text-muted">{String(worker.availability_note ?? "")}</p>
          </div>
        </Section>

        <Section title="Data freshness" description="Stored price and ingestion recency.">
          <div className="space-y-2 p-3 text-xs">
            <div className="flex items-center justify-between"><span className="text-muted">Latest price bar</span><span>{relativeTime(data.data_freshness.latest_bar_at as string | null)}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Age (hours)</span><span>{String(data.data_freshness.freshness_hours ?? "—")}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Stale after</span><span>{String(data.data_freshness.stale_after_hours ?? "—")}h</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Last successful ingestion</span><span>{relativeTime(data.last_successful_ingestion)}</span></div>
            <div className="flex items-center justify-between"><span className="text-muted">Accepted / rejected (24h)</span><span>{String(data.provider_summary.records_accepted_24h ?? 0)} / {String(data.provider_summary.records_rejected_24h ?? 0)}</span></div>
          </div>
        </Section>
      </div>

      <Section
        title="Active alerts"
        description="Deterministic in-app thresholds. External webhook delivery is disabled unless configured."
        action={
          <Button size="sm" variant="secondary" onClick={() => runAction(() => api.post("/alerts/refresh"))}>
            <RefreshCw className="h-3.5 w-3.5" /> Re-evaluate
          </Button>
        }
      >
        {data.active_alerts.length === 0 ? (
          <div className="flex items-center gap-2 p-4 text-xs text-muted">
            <CheckCircle2 className="h-4 w-4 text-bull" /> No active alerts.
          </div>
        ) : (
          <ul className="divide-y divide-line/50">
            {data.active_alerts.map((alert) => (
              <li key={alert.id} className="flex flex-wrap items-center gap-2 px-4 py-3 text-xs">
                <ShieldAlert className={alert.severity === "critical" ? "h-4 w-4 text-bear" : "h-4 w-4 text-warn"} />
                <div className="min-w-0 flex-1">
                  <p className="font-medium">{alert.title} <Badge variant={alert.severity === "critical" ? "bear" : "warn"}>{alert.severity}</Badge></p>
                  <p className="text-[11px] text-muted">{alert.message} · {alert.occurrence_count}x · {relativeTime(alert.last_seen_at)}</p>
                </div>
                <Button size="sm" variant="ghost" onClick={() => runAction(() => api.post(`/alerts/${alert.id}/resolve`))}>Acknowledge</Button>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Recent job executions" description="Real records from job_executions: duration, retry count, processed and rejected counts.">
        {data.recent_jobs.length === 0 ? (
          <EmptyState title="No job executions recorded" />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Started</TableHead><TableHead>Job</TableHead><TableHead>Status</TableHead>
                <TableHead>Provider</TableHead><TableHead className="text-right">Duration</TableHead>
                <TableHead className="text-right">Retries</TableHead><TableHead className="text-right">Processed / rejected</TableHead>
                <TableHead>Error</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.recent_jobs.map((job) => (
                <TableRow key={job.id}>
                  <TableCell className="whitespace-nowrap text-[10px] text-muted">{relativeTime(job.started_at)}</TableCell>
                  <TableCell className="mono text-[11px]">{job.job_name} <span className="text-muted">({job.job_type})</span></TableCell>
                  <TableCell><Badge variant={statusVariant(job.status)}>{job.status}</Badge></TableCell>
                  <TableCell className="text-[10px] text-muted">{job.provider ?? "—"}</TableCell>
                  <TableCell className="mono text-right text-[10px]">{job.duration_ms != null ? `${job.duration_ms}ms` : "—"}</TableCell>
                  <TableCell className="mono text-right text-[10px]">{job.retry_count}/{job.max_retries}</TableCell>
                  <TableCell className="mono text-right text-[10px]">{job.records_processed} / {job.records_rejected}</TableCell>
                  <TableCell className="max-w-[220px] truncate text-[10px] text-bear/80" title={job.error ?? ""}>{job.error ?? "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>

      {data.failed_jobs.length > 0 ? (
        <Section title="Failed jobs" description="Failures and timeouts from the last executions.">
          <ul className="divide-y divide-line/50">
            {data.failed_jobs.slice(0, 8).map((job) => (
              <li key={job.id} className="flex flex-wrap items-center gap-2 px-4 py-2 text-xs">
                <AlertTriangle className="h-3.5 w-3.5 text-bear" />
                <span className="mono">{job.job_name}</span>
                <Badge variant="bear">{job.status}</Badge>
                <span className="text-muted">{job.error}</span>
                <span className="ml-auto text-[10px] text-muted"><Clock className="mr-1 inline h-3 w-3" />{relativeTime(job.started_at)}</span>
              </li>
            ))}
          </ul>
        </Section>
      ) : null}
    </div>
  );
}
