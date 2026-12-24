import { Cloud, PlugZap, RefreshCw, Send } from "lucide-react";
import { useState } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { StatCard } from "@/components/common/stat-card";
import { StatusBadge } from "@/components/common/domain-badges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { ApiError, api } from "@/lib/api";
import type { ColabStatus, MLJob } from "@/lib/types";
import { formatDateTime, relativeTime, truncate } from "@/lib/utils";

export default function ColabPanelPage() {
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const { data: status, loading, error, refetch } = useApi(
    () => api.get<ColabStatus>("/ml/status"),
    [],
  );
  const { data: jobs, refetch: refetchJobs } = useApi(
    () => api.get<MLJob[]>("/ml/jobs?limit=20"),
    [],
  );

  const createTestJob = async () => {
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      const job = await api.post<MLJob>("/ml/jobs", {
        kind: "inference",
        payload: {
          connectivity_test: true,
          note: "connectivity test",
          requested_at: new Date().toISOString(),
        },
      });
      setMessage(`Test job ${job.id.slice(0, 8)} queued. A notebook can now claim it.`);
      refetch();
      refetchJobs();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-72" />
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-20" />)}</div>
        <Skeleton className="h-60" />
      </div>
    );
  }
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Research bridge"
        title="Google Colab Connection"
        description="Pull-based job exchange between this backend and Colab notebooks. The production app does not depend on Colab being connected - local inference is the fallback."
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={() => { refetch(); refetchJobs(); }}>
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </Button>
            <Button size="sm" onClick={createTestJob} disabled={busy}>
              <Send className="h-3.5 w-3.5" /> Queue test job
            </Button>
          </>
        }
      />

      {message ? <div className="rounded-lg border border-bull/20 bg-bull/5 px-3.5 py-2 text-xs text-bull">{message}</div> : null}
      {actionError ? <ErrorState message={actionError} /> : null}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
        <StatCard
          label="Worker link"
          value={status?.connected ? "connected" : "disconnected"}
          tone={status?.connected ? "bull" : "default"}
          icon={<PlugZap className="h-4 w-4" />}
        />
        <StatCard label="Pending jobs" value={status?.pending_jobs ?? 0} tone="warn" />
        <StatCard label="Running" value={status?.running_jobs ?? 0} />
        <StatCard label="Completed" value={status?.completed_jobs ?? 0} tone="bull" />
        <StatCard label="Failed" value={status?.failed_jobs ?? 0} tone="bear" />
      </div>

      <Card className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 text-xs">
        <span className="text-muted">Last heartbeat: <span className="text-ink">{relativeTime(status?.last_heartbeat)}</span></span>
        <span className="text-muted">Last prediction: <span className="text-ink">{relativeTime(status?.last_prediction_at)}</span></span>
        <span className="text-muted">Current model: <span className="text-ink">{status?.current_model ?? "none"}</span></span>
        <span className="text-muted">Active experiment: <span className="text-ink">{status?.active_experiment?.name ?? "none"}</span></span>
      </Card>

      <div className="grid gap-4 xl:grid-cols-3">
        <Section title="Connected workers" description="Heartbeats within the last 10 minutes count as online." className="xl:col-span-2">
          {!status || status.workers.length === 0 ? (
            <EmptyState
              title="No research worker has connected yet"
              description="Run notebook 00_environment_and_connectivity.ipynb in Colab with a scoped experiment token to register a heartbeat."
              icon={<Cloud className="h-5 w-5" />}
            />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Worker</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Model</TableHead>
                  <TableHead className="text-right">Done</TableHead>
                  <TableHead className="text-right">Failed</TableHead>
                  <TableHead>Last seen</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {status.workers.map((worker) => (
                  <TableRow key={worker.worker_id}>
                    <TableCell className="mono text-xs">{worker.worker_id}</TableCell>
                    <TableCell><Badge variant={worker.is_online ? "bull" : "outline"}>{worker.is_online ? "online" : "offline"}</Badge></TableCell>
                    <TableCell className="text-xs">{worker.current_model ?? "—"}</TableCell>
                    <TableCell className="mono text-right text-xs">{worker.jobs_completed}</TableCell>
                    <TableCell className="mono text-right text-xs text-bear">{worker.jobs_failed}</TableCell>
                    <TableCell className="text-[10px] text-muted">{relativeTime(worker.last_seen_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Section>

        <Section title="Connect a notebook" description="Tokens are created server-side and never touch frontend code.">
          <ol className="list-inside list-decimal space-y-2.5 px-4 py-3 text-[11px] leading-5 text-muted">
            <li>
              Start the backend: <code className="rounded bg-panel2 px-1 py-0.5 font-mono text-[10px] text-ink">uvicorn app.main:app --reload</code>
            </li>
            <li>
              Create an experiment token:
              <pre className="mt-1 overflow-x-auto rounded-md border border-line bg-bg p-2 font-mono text-[10px] text-ink">{`python -m app.cli create-token \\
  --name colab --scopes ml:read,ml:write`}</pre>
              Copy it once - it is stored hashed and never shown again.
            </li>
            <li>Store it in Colab secrets as <code className="font-mono text-[10px] text-ink">MARKETPULSE_TOKEN</code> and the API URL as <code className="font-mono text-[10px] text-ink">MARKETPULSE_API_URL</code>.</li>
            <li>Run <code className="font-mono text-[10px] text-ink">notebooks/00_environment_and_connectivity.ipynb</code>, then the live shadow-testing notebook.</li>
            <li>Never paste the token into the browser, frontend bundle or a public notebook output.</li>
          </ol>
        </Section>
      </div>

      <Section title="Recent jobs" description="Leases expire so disconnected runtimes cannot hold jobs forever.">
        {!jobs || jobs.length === 0 ? (
          <EmptyState title="No jobs yet" description="Queue a test job above, or let a notebook submit one." />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Job</TableHead>
                <TableHead>Kind</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Worker</TableHead>
                <TableHead>Attempts</TableHead>
                <TableHead>Created</TableHead>
                <TableHead>Result</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {jobs.map((job) => (
                <TableRow key={job.id}>
                  <TableCell className="mono text-[11px]">{job.id.slice(0, 8)}</TableCell>
                  <TableCell className="text-xs">{job.kind}</TableCell>
                  <TableCell><StatusBadge status={job.status} /></TableCell>
                  <TableCell className="text-[10px] text-muted">{job.claimed_by ?? "—"}</TableCell>
                  <TableCell className="mono text-xs">{job.attempts}</TableCell>
                  <TableCell className="text-[10px] text-muted">{formatDateTime(job.created_at)}</TableCell>
                  <TableCell className="max-w-[280px] truncate text-[10px] text-muted" title={JSON.stringify(job.result)}>
                    {job.result ? truncate(JSON.stringify(job.result), 120) : job.error ?? "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>
    </div>
  );
}
