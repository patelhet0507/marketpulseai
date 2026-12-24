import { cn, formatPercent } from "@/lib/utils";

export function ProbabilityBar({
  bullish,
  bearish,
  neutral,
  showLegend = false,
  className,
}: {
  bullish: number;
  bearish: number;
  neutral: number;
  showLegend?: boolean;
  className?: string;
}) {
  const total = bullish + bearish + neutral || 1;
  const b = (bullish / total) * 100;
  const s = (bearish / total) * 100;
  const n = (neutral / total) * 100;
  return (
    <div className={cn("space-y-1.5", className)}>
      <div
        className="flex h-1.5 w-full overflow-hidden rounded-full bg-white/5"
        role="img"
        aria-label={`Bullish ${formatPercent(bullish)}, Bearish ${formatPercent(bearish)}, Neutral ${formatPercent(neutral)}`}
      >
        <span className="bg-bull" style={{ width: `${b}%` }} />
        <span className="bg-bear" style={{ width: `${s}%` }} />
        <span className="bg-muted/40" style={{ width: `${n}%` }} />
      </div>
      {showLegend ? (
        <div className="flex justify-between text-[10px] text-muted">
          <span className="text-bull">Bull {formatPercent(bullish, 0)}</span>
          <span className="text-bear">Bear {formatPercent(bearish, 0)}</span>
          <span>Neutral {formatPercent(neutral, 0)}</span>
        </div>
      ) : null}
    </div>
  );
}
