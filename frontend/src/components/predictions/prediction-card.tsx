import { ArrowUpRight, ChevronDown } from "lucide-react";
import { Link } from "react-router-dom";
import { type ReactNode } from "react";
import {
  CalibrationBadge,
  DirectionBadge,
  ImpactBadge,
  StatusBadge,
  SyntheticBadge,
} from "@/components/common/domain-badges";
import { ProbabilityBar } from "@/components/common/probability-bar";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import type { Prediction } from "@/lib/types";
import { formatPercent, formatSignedPercent, relativeTime, titleCase } from "@/lib/utils";

export function PredictionCard({
  prediction,
  showIdentity = true,
  actions,
}: {
  prediction: Prediction;
  showIdentity?: boolean;
  actions?: ReactNode;
}) {
  const p = prediction;
  return (
    <Card className="p-3.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <DirectionBadge direction={p.direction} />
        <ImpactBadge impact={p.impact_category} />
        <Badge variant="outline">{p.horizon_days}d horizon</Badge>
        <CalibrationBadge calibrated={p.is_calibrated} />
        <StatusBadge status={p.status} />
        {p.is_synthetic ? <SyntheticBadge /> : null}
        <span className="ml-auto text-[10px] text-muted">
          {p.model_name ?? "model"} {p.model_version ? `v${p.model_version}` : ""} · {relativeTime(p.predicted_at)}
        </span>
      </div>

      {showIdentity && (p.ticker || p.headline) ? (
        <div className="mt-2 flex flex-wrap items-baseline gap-2 text-xs">
          {p.ticker ? (
            <span className="mono font-semibold text-ink">
              {p.ticker} <span className="font-normal text-muted">{p.exchange}</span>
            </span>
          ) : null}
          {p.company_name ? <span className="text-muted">{p.company_name}</span> : null}
          {p.headline ? <span className="w-full truncate text-[11px] text-muted">{p.headline}</span> : null}
        </div>
      ) : null}

      <p className="mt-3 text-[9px] font-semibold uppercase tracking-wider text-accent">Model prediction · directional probabilities</p>
      <div className="mt-1 grid gap-2 sm:grid-cols-[1fr_auto] sm:items-center">
        <ProbabilityBar bullish={p.p_bullish} bearish={p.p_bearish} neutral={p.p_neutral} showLegend />
        <div className="flex items-center justify-between gap-4 text-right sm:block">
          <p className="mono text-xs font-medium">{formatPercent(p.confidence, 0)} confidence</p>
          <p className="text-[10px] text-muted">
            model-estimated AR {formatSignedPercent(p.expected_abnormal_return)}
          </p>
        </div>
      </div>

      {p.status === "EXPIRED" && p.expiry_reason ? (
        <p className="mt-2 rounded-md border border-warn/20 bg-warn/5 px-2.5 py-1.5 text-[10px] text-warn">
          Expired: {p.expiry_reason}
        </p>
      ) : null}
      {p.status === "INVALIDATED" && p.invalidation_reason ? (
        <p className="mt-2 rounded-md border border-bear/20 bg-bear/5 px-2.5 py-1.5 text-[10px] text-bear">
          Invalidated: {p.invalidation_reason}
        </p>
      ) : null}

      {p.outcome ? (
        <div className="mt-2.5 rounded-md border border-line bg-panel2 px-2.5 py-1.5 text-[11px]">
          <span className="text-muted">Actual stored outcome: </span>
          <span
            className={
              p.outcome.outcome_label === "bullish"
                ? "text-bull"
                : p.outcome.outcome_label === "bearish"
                  ? "text-bear"
                  : "text-ink"
            }
          >
            {titleCase(p.outcome.outcome_label)}
          </span>
          <span className="text-muted"> · abnormal return </span>
          <span className="mono">{formatSignedPercent(p.outcome.abnormal_return)}</span>
          <span className="text-muted"> · prices: {p.outcome.price_source}</span>
          {p.outcome.is_synthetic ? <span className="ml-1 text-warn">(synthetic)</span> : null}
        </div>
      ) : null}

      <Link to={`/predictions/${p.id}`} className="focus-ring mt-2.5 inline-flex min-h-11 items-center gap-1 rounded-md px-2 text-[11px] text-accent hover:bg-accent/5">
        Prediction details <ArrowUpRight className="h-3.5 w-3.5" />
      </Link>

      {actions ? <div className="mt-2.5 flex flex-wrap items-center gap-2">{actions}</div> : null}

      {p.explanation ? (
        <details className="group mt-2.5 text-[11px] text-muted">
          <summary className="focus-ring inline-flex cursor-pointer list-none items-center gap-1 rounded text-accent/80 hover:text-accent">
            AI explanation &amp; caveats <ChevronDown className="h-3 w-3 transition-transform group-open:rotate-180" />
          </summary>
          <p className="mt-1.5 leading-5">{p.explanation}</p>
          {p.risk_factors.length > 0 ? (
            <div className="mt-2">
              <p className="text-[9px] font-semibold uppercase tracking-wider text-warn">Risk factors</p>
              <ul className="mt-0.5 list-inside list-disc space-y-0.5">
                {p.risk_factors.map((risk) => (
                  <li key={risk}>{risk}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {p.missing_information.length > 0 ? (
            <div className="mt-2">
              <p className="text-[9px] font-semibold uppercase tracking-wider text-muted">Missing information</p>
              <ul className="mt-0.5 list-inside list-disc space-y-0.5">
                {p.missing_information.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          ) : null}
        </details>
      ) : null}
    </Card>
  );
}
