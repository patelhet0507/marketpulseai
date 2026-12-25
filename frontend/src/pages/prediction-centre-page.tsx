import { BrainCircuit, PlayCircle, RefreshCw } from "lucide-react";
import { useState } from "react";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { PageHeader } from "@/components/common/page-header";
import { PredictionCard } from "@/components/predictions/prediction-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/useApi";
import { ApiError, api, buildQuery } from "@/lib/api";
import type { Page, Prediction } from "@/lib/types";
import { DIRECTION_OPTIONS, HORIZON_OPTIONS, IMPACT_OPTIONS, PREDICTION_STATUSES } from "@/lib/constants";

const PAGE_SIZE = 20;

interface EvaluationResult {
  evaluated: number;
  waiting: number;
  failed: number;
  errors: string[];
}

export default function PredictionCentrePage() {
  const [horizon, setHorizon] = useState("");
  const [direction, setDirection] = useState("");
  const [impact, setImpact] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [evaluating, setEvaluating] = useState<string | null>(null);
  const [invalidatingId, setInvalidatingId] = useState<string | null>(null);
  const [invalidationReason, setInvalidationReason] = useState("");

  const { data, loading, error, refetch } = useApi(
    () =>
      api.get<Page<Prediction>>(
        `/predictions${buildQuery({
          horizon: horizon || undefined,
          direction: direction || undefined,
          impact: impact || undefined,
          status: status || undefined,
          limit: PAGE_SIZE,
          offset,
        })}`,
      ),
    [horizon, direction, impact, status, offset],
  );

  const evaluatePending = async () => {
    setMessage(null);
    setActionError(null);
    try {
      const result = await api.post<EvaluationResult>("/predictions/evaluate-pending?limit=100");
      setMessage(
        `Evaluated ${result.evaluated}, waiting on data ${result.waiting}, failed ${result.failed}.` +
          (result.errors.length ? ` First errors: ${result.errors.slice(0, 3).join(" | ")}` : ""),
      );
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    }
  };

  const evaluateOne = async (predictionId: string) => {
    setEvaluating(predictionId);
    setActionError(null);
    setMessage(null);
    try {
      await api.post(`/predictions/${predictionId}/evaluate`, { allow_synthetic: false });
      setMessage("Outcome evaluated and stored. The prediction itself was not modified.");
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setEvaluating(null);
    }
  };

  const invalidate = async (predictionId: string) => {
    setActionError(null);
    setMessage(null);
    try {
      await api.post(`/predictions/${predictionId}/invalidate`, { reason: invalidationReason });
      setMessage("Prediction invalidated. The original prediction is preserved with a reason.");
      setInvalidatingId(null);
      setInvalidationReason("");
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    }
  };

  const isTerminal = (status: string) => ["EVALUATED", "EXPIRED", "INVALIDATED"].includes(status);

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="AI output stream"
        title="Prediction Centre"
        description="Every prediction is an immutable snapshot with model version, probabilities, evidence quality and caveats. Evaluation writes a separate outcome record."
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={refetch}>
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </Button>
            <Button size="sm" onClick={evaluatePending}>
              <PlayCircle className="h-3.5 w-3.5" /> Evaluate pending
            </Button>
          </>
        }
      />

      <DataModeBanner mode={data?.items.some((p) => p.is_synthetic) ? "mixed" : "live"} />

      {message ? (
        <div className="rounded-lg border border-bull/20 bg-bull/5 px-3.5 py-2 text-xs text-bull">{message}</div>
      ) : null}
      {actionError ? <ErrorState message={actionError} /> : null}

      <Card className="flex flex-wrap items-center gap-2 p-3">
        <Select value={horizon} onChange={(e) => { setHorizon(e.target.value); setOffset(0); }} className="w-auto" aria-label="Horizon">
          <option value="">All horizons</option>
          {HORIZON_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>{option.label}</option>
          ))}
        </Select>
        <Select value={direction} onChange={(e) => { setDirection(e.target.value); setOffset(0); }} className="w-auto" aria-label="Direction">
          <option value="">All directions</option>
          {DIRECTION_OPTIONS.map((option) => <option key={option} value={option}>{option}</option>)}
        </Select>
        <Select value={impact} onChange={(e) => { setImpact(e.target.value); setOffset(0); }} className="w-auto" aria-label="Impact">
          <option value="">All impacts</option>
          {IMPACT_OPTIONS.map((option) => <option key={option} value={option}>{option}</option>)}
        </Select>
        <Select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }} className="w-auto" aria-label="Status">
          <option value="">All statuses</option>
          {PREDICTION_STATUSES.map((option) => <option key={option} value={option}>{option}</option>)}
        </Select>
        <Badge variant="outline" className="ml-auto">
          <BrainCircuit className="h-3 w-3" /> probabilities are uncalibrated unless marked
        </Badge>
      </Card>

      {error ? (
        <ErrorState message={error} onRetry={refetch} />
      ) : loading ? (
        <div className="space-y-2">
          {Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-32" />)}
        </div>
      ) : !data || data.items.length === 0 ? (
        <Card>
          <EmptyState
            title="No predictions match"
            description="Predictions are created when an event is matched to an instrument. Ingest news first, then predict the event."
          />
        </Card>
      ) : (
        <>
          <div className="space-y-2">
            {data.items.map((prediction) => (
              <PredictionCard
                key={prediction.id}
                prediction={prediction}
                actions={
                  prediction.outcome || isTerminal(prediction.status) ? null : (
                    <div className="w-full space-y-1.5">
                      <div className="flex flex-wrap gap-1.5">
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={evaluating === prediction.id}
                          onClick={() => evaluateOne(prediction.id)}
                        >
                          {evaluating === prediction.id ? "Evaluating…" : "Evaluate outcome"}
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => {
                            setInvalidatingId(invalidatingId === prediction.id ? null : prediction.id);
                            setInvalidationReason("");
                          }}
                        >
                          Invalidate
                        </Button>
                      </div>
                      {invalidatingId === prediction.id ? (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Input
                            aria-label={`Invalidation reason for prediction by ${prediction.ticker ?? "model"}`}
                            value={invalidationReason}
                            onChange={(event) => setInvalidationReason(event.target.value)}
                            placeholder="Reason (required, min 5 chars)"
                            className="h-8 max-w-sm text-xs"
                          />
                          <Button
                            size="sm"
                            variant="danger"
                            disabled={invalidationReason.trim().length < 5}
                            onClick={() => invalidate(prediction.id)}
                          >
                            Confirm
                          </Button>
                          <Button size="sm" variant="ghost" onClick={() => setInvalidatingId(null)}>
                            Cancel
                          </Button>
                        </div>
                      ) : null}
                    </div>
                  )
                }
              />
            ))}
          </div>
          <Card className="overflow-hidden">
            <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
          </Card>
        </>
      )}
    </div>
  );
}
