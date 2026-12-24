import { Cpu, FlaskConical, RefreshCw, ShieldAlert } from "lucide-react";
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
import { api } from "@/lib/api";
import type { AdapterDescriptor, MetricsSummary, ModelRecord } from "@/lib/types";
import { formatPercent, relativeTime, titleCase } from "@/lib/utils";

interface AdapterResponse {
  adapters: AdapterDescriptor[];
  note: string;
}

export default function ModelLabPage() {
  const { data: adapters, loading: adaptersLoading, error: adaptersError, refetch } = useApi(
    () => api.get<AdapterResponse>("/ml/adapters"),
    [],
  );
  const { data: models } = useApi(() => api.get<ModelRecord[]>("/ml/models"), []);
  const { data: metrics } = useApi(() => api.get<MetricsSummary>("/ml/metrics"), []);

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Research bench"
        title="Model Laboratory"
        description="Interchangeable inference adapters, registered model versions and stored performance metrics. Unavailable models are reported, never simulated."
        actions={
          <Button variant="secondary" size="sm" onClick={refetch}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        }
      />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <StatCard label="Adapters" value={(adapters?.adapters ?? []).length} icon={<Cpu className="h-4 w-4" />} />
        <StatCard label="Available now" value={(adapters?.adapters ?? []).filter((a) => a.available).length} tone="bull" />
        <StatCard label="Registered models" value={(models ?? []).length} icon={<FlaskConical className="h-4 w-4" />} />
        <StatCard label="Evaluated predictions" value={metrics?.evaluated_predictions ?? 0} hint={`${metrics?.synthetic_evaluations ?? 0} synthetic excluded`} />
      </div>

      {adaptersError ? (
        <ErrorState message={adaptersError} onRetry={refetch} />
      ) : adaptersLoading ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-32" />)}
        </div>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {(adapters?.adapters ?? []).map((adapter) => (
            <div key={adapter.key} className="panel flex flex-col gap-2 p-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-sm font-medium">{adapter.display_name}</p>
                  <p className="mono text-[10px] text-muted">{adapter.key} · v{adapter.version}</p>
                </div>
                <Badge variant={adapter.available ? "bull" : "outline"}>
                  {adapter.available ? "available" : "unavailable"}
                </Badge>
              </div>
              <p className="text-[11px] leading-5 text-muted">{adapter.availability_reason}</p>
              <div className="mt-auto flex flex-wrap gap-1">
                <Badge variant="outline">{titleCase(adapter.kind)}</Badge>
                {adapter.requires.map((requirement) => (
                  <Badge key={requirement} variant="default">{requirement}</Badge>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="grid gap-4 xl:grid-cols-2">
        <Section title="Registered model versions" description="Weights and dataset licences must be recorded before use.">
          {!models || models.length === 0 ? (
            <EmptyState title="No models registered" />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Model</TableHead>
                  <TableHead>Kind</TableHead>
                  <TableHead>Provider</TableHead>
                  <TableHead>Licence</TableHead>
                  <TableHead>Active</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {models.map((model) => (
                  <TableRow key={model.id}>
                    <TableCell>
                      <p className="text-xs font-medium">{model.name}</p>
                      <p className="text-[10px] text-muted">v{model.version} · {relativeTime(model.created_at)}</p>
                    </TableCell>
                    <TableCell className="text-xs">{titleCase(model.kind)}</TableCell>
                    <TableCell className="text-xs text-muted">{model.provider}</TableCell>
                    <TableCell className="max-w-[180px] truncate text-[10px] text-muted" title={model.weights_license ?? ""}>
                      {model.weights_license ?? "not recorded"}
                    </TableCell>
                    <TableCell>
                      <Badge variant={model.is_active ? "bull" : "outline"}>{model.is_active ? "yes" : "no"}</Badge>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Section>

        <Section title="Stored metrics" description="Computed from evaluated predictions; synthetic outcomes excluded.">
          {metrics?.disclaimer ? (
            <div className="flex items-start gap-2 border-b border-line/60 px-4 py-2 text-[10px] text-muted">
              <ShieldAlert className="mt-0.5 h-3 w-3 shrink-0 text-warn" /> {metrics.disclaimer}
            </div>
          ) : null}
          {!metrics || metrics.by_model.length === 0 ? (
            <EmptyState title="No real evaluations yet" description="Synthetic demo outcomes are tracked separately and never counted here." />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Model</TableHead>
                  <TableHead className="text-right">Eval</TableHead>
                  <TableHead className="text-right">Accuracy</TableHead>
                  <TableHead className="text-right">Brier</TableHead>
                  <TableHead className="text-right">ECE</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {metrics.by_model.map((row, idx) => (
                  <TableRow key={String(row.model ?? idx)}>
                    <TableCell className="text-xs">{String(row.model ?? "—")}</TableCell>
                    <TableCell className="mono text-right text-xs">{String(row.evaluated ?? "—")}</TableCell>
                    <TableCell className="mono text-right text-xs">
                      {typeof row.accuracy === "number" ? formatPercent(row.accuracy) : "—"}
                    </TableCell>
                    <TableCell className="mono text-right text-xs">
                      {typeof row.brier_score === "number" ? row.brier_score.toFixed(3) : "—"}
                    </TableCell>
                    <TableCell className="mono text-right text-xs">
                      {typeof row.calibration_error === "number" ? row.calibration_error.toFixed(3) : "—"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Section>
      </div>
    </div>
  );
}
