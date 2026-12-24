import {
  Activity,
  BarChart3,
  BrainCircuit,
  Clock,
  Database,
  History,
  Play,
  RefreshCw,
  ShieldAlert,
  Target,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { StatCard } from "@/components/common/stat-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { ApiError, api, buildQuery } from "@/lib/api";
import type {
  BreakdownRow,
  CalibrationBin,
  DirectionMetrics,
  LifecycleSummary,
  MaturityStats,
  ModelComparison,
  ResearchEvaluation,
  ReturnMetrics,
} from "@/lib/types";
import { formatDate, formatDateTime, formatPercent, relativeTime } from "@/lib/utils";

const STATUS_VARIANTS: Record<string, "bull" | "bear" | "warn" | "info" | "outline"> = {
  EVALUATED: "bull",
  PARTIALLY_EVALUATED: "info",
  INSUFFICIENT_DATA: "warn",
  NOT_EVALUATED: "outline",
  MODEL_UNAVAILABLE: "bear",
};

function EvaluationStatus({ status }: { status: string }) {
  return <Badge variant={STATUS_VARIANTS[status] ?? "outline"}>{status.replace(/_/g, " ")}</Badge>;
}

function pct(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : formatPercent(value);
}

function Metric({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="rounded-lg border border-line bg-panel2 px-2.5 py-2">
      <p className="text-[9px] font-semibold uppercase tracking-wider text-muted">{label}</p>
      <p className="mono mt-0.5 text-xs font-semibold">{value}</p>
      {hint ? <p className="mt-0.5 text-[9px] leading-3 text-muted">{hint}</p> : null}
    </div>
  );
}

function CalibrationTable({ bins }: { bins: CalibrationBin[] }) {
  if (bins.length === 0) return null;
  return (
    <details className="text-[10px]">
      <summary className="cursor-pointer text-accent/80 hover:text-accent">Calibration diagnostics</summary>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Confidence bin</TableHead>
            <TableHead className="text-right">n</TableHead>
            <TableHead className="text-right">Avg confidence</TableHead>
            <TableHead className="text-right">Accuracy</TableHead>
            <TableHead className="text-right">Gap</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {bins.map((bin) => (
            <TableRow key={bin.bin}>
              <TableCell className="mono text-[10px]">{bin.bin}</TableCell>
              <TableCell className="mono text-right text-[10px]">{bin.count}</TableCell>
              <TableCell className="mono text-right text-[10px]">{pct(bin.avg_confidence)}</TableCell>
              <TableCell className="mono text-right text-[10px]">{pct(bin.accuracy)}</TableCell>
              <TableCell className="mono text-right text-[10px] text-warn">
                {pct(bin.accuracy - bin.avg_confidence)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </details>
  );
}

function DirectionBlock({ direction }: { direction: DirectionMetrics }) {
  const insufficient = direction.status !== "EVALUATED";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted">
        <EvaluationStatus status={direction.status} />
        <span>n = {direction.n}</span>
        <span>· evaluable {direction.evaluable}</span>
        <span>· abstentions {direction.abstentions}</span>
        {direction.coverage != null ? <span>· coverage {pct(direction.coverage)}</span> : null}
      </div>
      {direction.n === 0 ? (
        <p className="text-[11px] text-muted">No labelled outcomes yet.</p>
      ) : insufficient ? (
        <p className="rounded-md border border-warn/20 bg-warn/5 px-2.5 py-1.5 text-[10px] text-warn">
          INSUFFICIENT_DATA: metrics are withheld below the configured minimum sample size. Nothing is
          estimated or filled in.
        </p>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
            <Metric label="Accuracy" value={pct(direction.accuracy)} hint="conditional on non-abstention" />
            <Metric label="Conservative" value={pct(direction.accuracy_conservative)} hint="abstentions counted wrong" />
            <Metric label="Balanced acc" value={pct(direction.balanced_accuracy)} />
            <Metric label="Precision" value={pct(direction.precision)} hint="bullish" />
            <Metric label="Recall" value={pct(direction.recall)} hint="bullish" />
            <Metric label="F1" value={pct(direction.f1)} hint="bullish" />
            <Metric label="Brier" value={direction.brier_score?.toFixed(4) ?? "—"} hint="probability score" />
            <Metric label="ROC-AUC" value={direction.roc_auc?.toFixed(3) ?? "—"} />
            <Metric label="PR-AUC" value={direction.pr_auc?.toFixed(3) ?? "—"} />
            <Metric label="Calibration err" value={direction.calibration_error?.toFixed(4) ?? "—"} hint="ECE" />
          </div>
          {direction.confusion ? (
            <details className="text-[10px] text-muted">
              <summary className="cursor-pointer text-accent/80 hover:text-accent">Confusion matrix</summary>
              <div className="mt-1 overflow-x-auto">
                <table className="text-[10px]">
                  <thead>
                    <tr>
                      <th className="px-2 py-1 text-left text-muted">actual \ predicted</th>
                      {direction.confusion.labels.map((label) => (
                        <th key={label} className="px-2 py-1 text-right text-muted">{label}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {direction.confusion.matrix.map((row, rowIndex) => (
                      <tr key={direction.confusion!.labels[rowIndex]} className="border-t border-line/40">
                        <td className="px-2 py-1 text-muted">{direction.confusion!.labels[rowIndex]}</td>
                        {row.map((value, columnIndex) => (
                          <td key={columnIndex} className="mono px-2 py-1 text-right">{value}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ) : null}
          <CalibrationTable bins={direction.calibration_bins} />
        </>
      )}
    </div>
  );
}

function ReturnBlock({ returns }: { returns: ReturnMetrics }) {
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
      <Metric label="MAE" value={returns.mae?.toFixed(4) ?? "—"} hint="expected vs realized AR" />
      <Metric label="RMSE" value={returns.rmse?.toFixed(4) ?? "—"} />
      <Metric label="Mean AR" value={returns.mean_abnormal_return != null ? formatPercent(returns.mean_abnormal_return) : "—"} hint="realized" />
      <Metric label="Median AR" value={returns.median_abnormal_return != null ? formatPercent(returns.median_abnormal_return) : "—"} />
      <Metric label="Return sample" value={returns.n} hint={returns.status} />
    </div>
  );
}

function BreakdownTable({ rows }: { rows: BreakdownRow[] }) {
  if (rows.length === 0) {
    return <p className="px-4 py-4 text-[11px] text-muted">No evaluated outcomes for this grouping.</p>;
  }
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Group</TableHead>
          <TableHead className="text-right">n</TableHead>
          <TableHead>Status</TableHead>
          <TableHead className="text-right">Accuracy</TableHead>
          <TableHead className="text-right">Balanced</TableHead>
          <TableHead className="text-right">Brier</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={row.group}>
            <TableCell className="text-xs">{row.group}</TableCell>
            <TableCell className="mono text-right text-xs">{row.n}</TableCell>
            <TableCell><EvaluationStatus status={row.status} /></TableCell>
            <TableCell className="mono text-right text-xs">{pct(row.accuracy)}</TableCell>
            <TableCell className="mono text-right text-xs">{pct(row.balanced_accuracy)}</TableCell>
            <TableCell className="mono text-right text-xs">{row.brier_score?.toFixed(4) ?? "—"}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export default function AccuracyTrackerPage() {
  const [horizon, setHorizon] = useState("3");
  const [maturity, setMaturity] = useState<MaturityStats | null>(null);
  const [runningMaturity, setRunningMaturity] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const lifecycle = useApi(() => api.get<LifecycleSummary>("/research/lifecycle"), []);
  const evaluation = useApi(() => api.get<ResearchEvaluation>("/research/evaluation"), []);
  const comparison = useApi(
    () => api.get<ModelComparison>(`/research/model-comparison${buildQuery({ horizon: Number(horizon) })}`),
    [horizon],
  );

  const runMaturity = async () => {
    setRunningMaturity(true);
    setActionError(null);
    try {
      const stats = await api.post<MaturityStats>("/predictions/maturity/run?limit=500");
      setMaturity(stats);
      lifecycle.refetch();
      evaluation.refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setRunningMaturity(false);
    }
  };

  const report = evaluation.data;
  const summary = lifecycle.data;

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Research validation"
        title="Accuracy Tracker"
        description="Prediction lifecycle, matured outcomes and evidence-based evaluation. Every number carries its sample size; groups below the minimum sample are marked INSUFFICIENT_DATA."
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={() => { lifecycle.refetch(); evaluation.refetch(); comparison.refetch(); }}>
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </Button>
            <Button size="sm" onClick={runMaturity} disabled={runningMaturity}>
              <Play className="h-3.5 w-3.5" /> {runningMaturity ? "Checking…" : "Run maturity engine"}
            </Button>
          </>
        }
      />

      {report ? <DataModeBanner mode={report.data_mode as "live" | "demo" | "mixed"} /> : null}
      {actionError ? <ErrorState message={actionError} /> : null}
      {maturity ? (
        <div className="rounded-lg border border-accent/20 bg-accent/5 px-3.5 py-2 text-xs text-accent">
          Maturity run: examined {maturity.examined} · waiting {maturity.waiting} · outcome available{" "}
          {maturity.outcome_available} · expired {maturity.expired} · skipped {maturity.skipped}
          {Object.keys(maturity.reasons).length ? ` · ${Object.entries(maturity.reasons).map(([reason, count]) => `${reason} (${count})`).join("; ")}` : ""}
        </div>
      ) : null}

      <Section
        title="Prediction lifecycle"
        description="Immutable predictions advance only through the lifecycle state machine. Expired and invalidated predictions keep their reason."
      >
        {lifecycle.loading ? (
          <div className="grid grid-cols-2 gap-2 p-4 sm:grid-cols-4 xl:grid-cols-7">
            {Array.from({ length: 7 }).map((_, index) => <Skeleton key={index} className="h-16" />)}
          </div>
        ) : lifecycle.error ? (
          <ErrorState message={lifecycle.error} onRetry={lifecycle.refetch} />
        ) : !summary ? (
          <EmptyState title="No lifecycle data" />
        ) : (
          <>
            <div className="grid grid-cols-2 gap-2 p-3 sm:grid-cols-4 xl:grid-cols-7">
              {[
                ["Total", summary.total],
                ["Predicted", summary.predicted],
                ["Waiting", summary.waiting],
                ["Outcome available", summary.outcome_available],
                ["Evaluated", summary.evaluated],
                ["Expired", summary.expired],
                ["Invalidated", summary.invalidated],
              ].map(([label, value]) => (
                <Metric key={String(label)} label={String(label)} value={value} />
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-3 border-t border-line/60 px-4 py-2 text-[10px] text-muted">
              <span className="inline-flex items-center gap-1"><Clock className="h-3 w-3" /> earliest prediction {formatDateTime(summary.earliest_predicted_at)}</span>
              <span>latest {relativeTime(summary.latest_predicted_at)}</span>
              {summary.notes.map((note) => <span key={note}>· {note}</span>)}
            </div>
          </>
        )}
      </Section>

      {evaluation.loading ? (
        <div className="space-y-2">
          <Skeleton className="h-8 w-64" />
          <Skeleton className="h-56" />
        </div>
      ) : evaluation.error ? (
        <ErrorState message={evaluation.error} onRetry={evaluation.refetch} />
      ) : !report ? null : (
        <>
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-panel px-3.5 py-2 text-[10px] text-muted">
            <Badge variant="outline"><Target className="h-3 w-3" /> min sample {report.min_samples}</Badge>
            <span>event window: {formatDate(report.window.event_start)} → {formatDate(report.window.event_end)}</span>
            <span>· evaluated: {formatDate(report.window.evaluated_start)} → {formatDate(report.window.evaluated_end)}</span>
            {Object.entries(report.status_summary).map(([status, count]) => (
              <Badge key={status} variant={STATUS_VARIANTS[status] ?? "outline"}>{status.replace(/_/g, " ")} · {count}</Badge>
            ))}
          </div>

          <Section
            title="Model evaluation"
            description="One block per model version and horizon. Metrics are withheld when the sample is too small; accuracy is never shown without n."
          >
            {report.models.length === 0 ? (
              <EmptyState
                title="No evaluated predictions yet"
                description="Predictions need matured future prices and a stored outcome. Run the maturity engine, then evaluate outcomes from the Prediction Centre."
                icon={<BrainCircuit className="h-5 w-5" />}
              />
            ) : (
              <div className="space-y-2 p-3">
                {report.models.map((model) => (
                  <Card key={`${model.model_id}-${model.horizon_days}`} className="overflow-hidden">
                    <CardHeader className="flex-row items-start justify-between gap-2 py-3">
                      <div>
                        <CardTitle className="flex flex-wrap items-center gap-2 text-xs">
                          {model.model_name}
                          <span className="font-normal text-muted">v{model.model_version}</span>
                          <Badge variant="outline">{model.horizon_days}d horizon</Badge>
                        </CardTitle>
                        <p className="mt-0.5 text-[9px] text-muted">
                          events {formatDate(model.window.event_start)} → {formatDate(model.window.event_end)} · outcomes evaluated {formatDate(model.window.evaluated_start)} → {formatDate(model.window.evaluated_end)}
                        </p>
                      </div>
                      <EvaluationStatus status={model.status} />
                    </CardHeader>
                    <CardContent className="space-y-3 pt-0">
                      <DirectionBlock direction={model.direction} />
                      <ReturnBlock returns={model.returns} />
                      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
                        <Metric label="FP rate" value={pct(model.operational.false_positive_rate)} hint={`${model.operational.false_positive_n} false positives`} />
                        <Metric label="FN rate" value={pct(model.operational.false_negative_rate)} hint={`${model.operational.false_negative_n} false negatives`} />
                        <Metric label="High-impact precision" value={pct(model.operational.high_impact_precision)} hint={`n = ${model.operational.high_impact_n}`} />
                        <Metric label="Awaiting outcome" value={model.operational.awaiting_outcomes} />
                        <Metric label="Expired" value={model.operational.expired} />
                        <Metric label="Invalidated" value={model.operational.invalidated} />
                        <Metric label="Synthetic excluded" value={model.operational.excluded_synthetic} />
                      </div>
                      {Object.keys(model.operational.exclusion_reasons).length > 0 ? (
                        <p className="text-[9px] text-muted">
                          Exclusion reasons:{" "}
                          {Object.entries(model.operational.exclusion_reasons).map(([reason, count]) => `${reason} (${count})`).join(", ")}
                        </p>
                      ) : null}
                      {model.notes.map((note) => (
                        <p key={note} className="flex items-start gap-1 text-[9px] leading-4 text-muted">
                          <ShieldAlert className="mt-0.5 h-2.5 w-2.5 shrink-0 text-warn" /> {note}
                        </p>
                      ))}
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </Section>

          <div className="grid gap-4 xl:grid-cols-2">
            <Section title="By horizon" description="Real outcomes only."><BreakdownTable rows={report.by_horizon} /></Section>
            <Section title="By market" description="Instrument country."><BreakdownTable rows={report.by_market} /></Section>
            <Section title="By sector" description="Instrument sector."><BreakdownTable rows={report.by_sector} /></Section>
            <Section title="By event category" description="Event taxonomy."><BreakdownTable rows={report.by_event_category} /></Section>
          </div>

          <Section
            title="Model comparison"
            description="Same horizon, common event/instrument keys where available. Unavailable models are marked, never scored."
            action={
              <Select value={horizon} onChange={(event) => setHorizon(event.target.value)} className="h-8 w-auto text-xs" aria-label="Comparison horizon">
                <option value="1">1-day horizon</option>
                <option value="3">3-day horizon</option>
                <option value="5">5-day horizon</option>
              </Select>
            }
          >
            {comparison.loading ? (
              <div className="p-4"><Skeleton className="h-32" /></div>
            ) : comparison.error ? (
              <ErrorState message={comparison.error} onRetry={comparison.refetch} />
            ) : !comparison.data ? null : (
              <>
                <div className="flex flex-wrap items-center gap-2 border-b border-line/60 px-4 py-2 text-[10px] text-muted">
                  <Badge variant="outline"><BarChart3 className="h-3 w-3" /> common keys {comparison.data.common_keys}</Badge>
                  <Badge variant={comparison.data.populations_identical ? "bull" : "warn"}>
                    {comparison.data.populations_identical ? "identical populations" : "populations differ - disclosed"}
                  </Badge>
                  <span>horizon {comparison.data.horizon_days}d</span>
                </div>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Model</TableHead>
                      <TableHead>Availability</TableHead>
                      <TableHead className="text-right">Predictions</TableHead>
                      <TableHead className="text-right">Evaluated</TableHead>
                      <TableHead className="text-right">Common</TableHead>
                      <TableHead className="text-right">Acc (common)</TableHead>
                      <TableHead className="text-right">Brier (common)</TableHead>
                      <TableHead>Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {comparison.data.rows.map((row, index) => (
                      <TableRow key={`${row.model_name}-${row.model_version}-${index}`}>
                        <TableCell>
                          <p className="text-xs font-medium">{row.model_name}</p>
                          <p className="text-[9px] text-muted">
                            {row.model_version}
                            {row.role === "REFERENCE" ? " · reference baseline" : ""}
                          </p>
                          {row.availability_reason ? <p className="max-w-[260px] text-[9px] leading-3 text-muted">{row.availability_reason}</p> : null}
                          {row.note ? <p className="max-w-[260px] text-[9px] leading-3 text-warn">{row.note}</p> : null}
                        </TableCell>
                        <TableCell><Badge variant={row.availability === "AVAILABLE" ? "bull" : "outline"}>{row.availability}</Badge></TableCell>
                        <TableCell className="mono text-right text-xs">{row.predictions}</TableCell>
                        <TableCell className="mono text-right text-xs">{row.evaluated}</TableCell>
                        <TableCell className="mono text-right text-xs">{row.common_evaluated}</TableCell>
                        <TableCell className="mono text-right text-xs">{pct(row.accuracy_common)}</TableCell>
                        <TableCell className="mono text-right text-xs">{row.brier_common?.toFixed(4) ?? "—"}</TableCell>
                        <TableCell><EvaluationStatus status={row.status} /></TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                <p className="border-t border-line/60 px-4 py-2 text-[9px] leading-4 text-muted">{comparison.data.disclaimer}</p>
              </>
            )}
          </Section>

          <Section title="Dataset & benchmark coverage" description="What the evaluation actually has access to.">
            <div className="grid grid-cols-2 gap-2 p-3 sm:grid-cols-3 xl:grid-cols-6">
              <Metric label="Instruments" value={report.coverage.instruments_total} hint={`${report.coverage.instruments_with_prices} with prices`} />
              <Metric label="Benchmarks" value={report.coverage.benchmark_instruments.join(", ") || "none"} />
              <Metric label="Horizons with outcomes" value={report.coverage.horizons_with_outcomes.join(", ") || "none"} />
              <Metric label="Predictions" value={report.coverage.predictions_total} />
              <Metric label="Evaluated" value={report.coverage.predictions_evaluated} />
              <Metric label="Waiting" value={report.coverage.predictions_waiting} />
              <Metric label="Expired" value={report.coverage.predictions_expired} />
              <Metric label="Invalidated" value={report.coverage.predictions_invalidated} />
              <Metric label="Synthetic" value={report.coverage.synthetic_predictions} hint="excluded from metrics" />
              <Metric label="Minimum sample" value={report.coverage.min_samples} />
            </div>
          </Section>

          <div className="space-y-1 rounded-lg border border-line bg-panel2 px-4 py-3 text-[10px] leading-5 text-muted">
            {report.notes.map((note) => <p key={note}>· {note}</p>)}
            <p className="flex items-start gap-1 pt-1 text-[10px] text-muted">
              <ShieldAlert className="mt-0.5 h-3 w-3 shrink-0 text-warn" /> {report.disclaimer}
            </p>
          </div>
        </>
      )}
    </div>
  );
}
