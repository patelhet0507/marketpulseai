import { History, Play, RefreshCw } from "lucide-react";
import { useState } from "react";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Label, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { ApiError, api } from "@/lib/api";
import type { BacktestMetrics, BacktestResponse, Experiment } from "@/lib/types";
import { formatDateTime, formatPercent, titleCase } from "@/lib/utils";
import { HORIZON_OPTIONS } from "@/lib/constants";

interface StoredModelResult {
  model_name: string;
  model_version: string;
  metrics: BacktestMetrics;
  notes?: string[];
}

const METRIC_ROWS: Array<{ key: keyof BacktestMetrics; label: string; percent?: boolean }> = [
  { key: "n", label: "Samples" },
  { key: "accuracy", label: "Accuracy", percent: true },
  { key: "balanced_accuracy", label: "Balanced accuracy", percent: true },
  { key: "precision", label: "Precision (bull)", percent: true },
  { key: "recall", label: "Recall (bull)", percent: true },
  { key: "f1", label: "F1 (bull)", percent: true },
  { key: "roc_auc", label: "ROC-AUC", percent: false },
  { key: "pr_auc", label: "PR-AUC", percent: false },
  { key: "brier_score", label: "Brier score", percent: false },
  { key: "calibration_error", label: "Calibration error", percent: false },
  { key: "mae_abnormal_return", label: "MAE abnormal return", percent: false },
  { key: "false_positives_per_day", label: "False positives / day", percent: false },
];

function formatMetric(value: number | null | undefined, percent?: boolean): string {
  if (value === null || value === undefined) return "—";
  if (percent) return formatPercent(value);
  return value.toFixed(4);
}

function MetricsTable({ models }: { models: StoredModelResult[] }) {
  const baselines = models[0]?.metrics ? null : null;
  void baselines;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Metric</TableHead>
          {models.map((model) => (
            <TableHead key={`${model.model_name}-${model.model_version}`} className="text-right">
              {model.model_name}
              <span className="ml-1 font-normal text-muted">v{model.model_version}</span>
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {METRIC_ROWS.map((row) => (
          <TableRow key={row.key}>
            <TableCell className="text-xs text-muted">{row.label}</TableCell>
            {models.map((model) => (
              <TableCell
                key={`${model.model_name}-${row.key}`}
                className="mono text-right text-xs"
              >
                {formatMetric(model.metrics[row.key] as number | null | undefined, row.percent)}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export default function BacktestingPage() {
  const [horizon, setHorizon] = useState("3");
  const [embargo, setEmbargo] = useState("5");
  const [minEvents, setMinEvents] = useState("10");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<BacktestResponse | null>(null);
  const [historyModels, setHistoryModels] = useState<StoredModelResult[] | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: history, refetch: refetchHistory } = useApi(
    () => api.get<Experiment[]>("/backtests"),
    [],
  );

  const runBacktest = async () => {
    setRunning(true);
    setActionError(null);
    setResult(null);
    setHistoryModels(null);
    try {
      const response = await api.post<BacktestResponse>("/backtests", {
        horizon_days: Number(horizon),
        embargo_days: Number(embargo),
        min_events: Number(minEvents),
      });
      setResult(response);
      refetchHistory();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setRunning(false);
    }
  };

  const loadHistory = async (runId: string) => {
    setActionError(null);
    try {
      const detail = await api.get<{ metrics: { models?: StoredModelResult[] } }>(`/backtests/${runId}`);
      setHistoryModels(detail.metrics?.models ?? []);
      setResult(null);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    }
  };

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Scientific evaluation"
        title="Historical Backtesting"
        description="Chronological 70/15/15 evaluation with an embargo, event-level grouping and identical test events across models. No future data can enter a stored prediction."
        actions={
          <Button variant="secondary" size="sm" onClick={() => { refetchHistory(); }}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh history
          </Button>
        }
      />

      {result ? <DataModeBanner mode={result.data_mode} /> : null}

      <Card className="p-4">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <Label htmlFor="horizon">Horizon</Label>
            <Select id="horizon" value={horizon} onChange={(e) => setHorizon(e.target.value)} className="mt-1 w-40">
              {HORIZON_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </Select>
          </div>
          <div>
            <Label htmlFor="embargo">Embargo (days)</Label>
            <Input id="embargo" type="number" min={0} max={30} value={embargo} onChange={(e) => setEmbargo(e.target.value)} className="mt-1 w-28" />
          </div>
          <div>
            <Label htmlFor="min-events">Minimum events</Label>
            <Input id="min-events" type="number" min={3} value={minEvents} onChange={(e) => setMinEvents(e.target.value)} className="mt-1 w-28" />
          </div>
          <Button onClick={runBacktest} disabled={running}>
            <Play className="h-3.5 w-3.5" /> {running ? "Running…" : "Run backtest"}
          </Button>
          <p className="text-[10px] leading-4 text-muted">
            Requires evaluated predictions with real (non-synthetic) outcomes and stored benchmark prices.
          </p>
        </div>
        {actionError ? (
          <div className="mt-3">
            <ErrorState message={actionError} hint="Backtests refuse synthetic-only history. Evaluate real outcomes first." />
          </div>
        ) : null}
      </Card>

      {running ? (
        <div className="space-y-2">
          <Skeleton className="h-24" />
          <Skeleton className="h-48" />
        </div>
      ) : null}

      {result ? (
        <Section title="Backtest result" description={`Run ${result.run_id.slice(0, 8)} · horizon ${result.horizon_days}d · ${result.events_evaluated} test events`}>
          <div className="grid grid-cols-2 gap-3 border-b border-line/60 px-4 py-3 text-xs sm:grid-cols-5">
            <div><p className="text-[9px] uppercase text-muted">Train</p><p className="mono">{result.split.train}</p></div>
            <div><p className="text-[9px] uppercase text-muted">Validation</p><p className="mono">{result.split.validation}</p></div>
            <div><p className="text-[9px] uppercase text-muted">Test</p><p className="mono">{result.split.test}</p></div>
            <div><p className="text-[9px] uppercase text-muted">Embargo</p><p className="mono">{result.split.embargo_days}d</p></div>
            <div><p className="text-[9px] uppercase text-muted">Event leakage</p><p className="mono">{result.split.duplicate_events_across_splits}</p></div>
          </div>
          {result.models.length === 0 ? (
            <EmptyState title="No model produced test predictions" />
          ) : (
            <MetricsTable
              models={result.models.map((model) => ({
                model_name: model.model_name,
                model_version: model.model_version,
                metrics: model.metrics,
                notes: model.notes,
              }))}
            />
          )}
          <div className="space-y-1 border-t border-line/60 px-4 py-3 text-[10px] leading-5 text-muted">
            <p>{result.disclaimer}</p>
            {result.models.flatMap((model) => model.notes).map((note) => <p key={note}>· {note}</p>)}
          </div>
        </Section>
      ) : null}

      {historyModels ? (
        <Section title="Stored run metrics" description="Read back from the immutable experiment record.">
          {historyModels.length === 0 ? <EmptyState title="No stored model metrics in this run" /> : <MetricsTable models={historyModels} />}
        </Section>
      ) : null}

      <Section title="Recent backtest runs" description="Persisted as experiment records with parameters and metrics.">
        {!history || history.length === 0 ? (
          <EmptyState
            title="No backtests yet"
            description="Run a backtest once real outcomes exist; synthetic demo outcomes are never used."
            icon={<History className="h-5 w-5" />}
          />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Run</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Horizon</TableHead>
                <TableHead>Created</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {history.map((run) => (
                <TableRow key={run.id}>
                  <TableCell className="mono text-[11px]">{run.id.slice(0, 8)}</TableCell>
                  <TableCell><Badge variant={run.status === "completed" ? "bull" : "warn"}>{titleCase(run.status)}</Badge></TableCell>
                  <TableCell className="text-xs">{String(run.params.horizon_days ?? "—")}d</TableCell>
                  <TableCell className="text-[10px] text-muted">{formatDateTime(run.created_at)}</TableCell>
                  <TableCell className="text-right">
                    <Button size="sm" variant="secondary" onClick={() => loadHistory(run.id)}>View metrics</Button>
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
