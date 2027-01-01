import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { formatPct, type DataStatus, type Tone } from "@/lib/market-tools";

const STATUS_META: Record<DataStatus, { label: string; className: string; dot: string }> = {
  live: { label: "LIVE", className: "border-bull/40 bg-bull/10 text-bull", dot: "bg-bull animate-pulse" },
  delayed: { label: "DELAYED", className: "border-info/40 bg-info/10 text-info", dot: "bg-info" },
  cached: { label: "CACHED", className: "border-warn/40 bg-warn/10 text-warn", dot: "bg-warn" },
  stale: { label: "STALE", className: "border-warn/50 bg-warn/15 text-warn", dot: "bg-warn" },
  unavailable: { label: "UNAVAILABLE", className: "border-line bg-white/5 text-muted", dot: "bg-muted" },
};

export function DataStatusBadge({ status, className }: { status: DataStatus | string; className?: string }) {
  const meta = STATUS_META[(status as DataStatus)] ?? STATUS_META.unavailable;
  return (
    <span
      title="Data freshness"
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border px-1.5 py-0.5 text-[10px] font-bold tracking-wider",
        meta.className,
        className,
      )}
    >
      <span className={cn("h-1.5 w-1.5 rounded-full", meta.dot)} />
      {meta.label}
    </span>
  );
}

const TONE_BADGE: Record<Tone, "bull" | "bear" | "warn" | "info" | "default"> = {
  bull: "bull",
  bear: "bear",
  warn: "warn",
  info: "info",
  neutral: "default",
};

const LABEL_EMOJI: Record<string, string> = {
  Bullish: "🟢",
  Bearish: "🔴",
  Neutral: "🟡",
  "Strong Momentum": "🔵",
  "High Volatility": "🟠",
  Sideways: "⚪",
  "Breakout Watch": "🟣",
  "Breakdown Watch": "🔻",
  Unavailable: "⚫",
};

export function SignalBadge({
  label,
  tone,
  size = "md",
  withDot = true,
}: {
  label: string;
  tone?: Tone;
  size?: "sm" | "md" | "lg";
  withDot?: boolean;
}) {
  const variant = TONE_BADGE[tone ?? "neutral"];
  const emoji = LABEL_EMOJI[label] ?? "•";
  return (
    <Badge
      variant={variant}
      className={cn(
        "whitespace-nowrap font-bold",
        size === "lg" && "px-3 py-1 text-xs",
        size === "sm" && "px-1.5 py-0 text-[9px]",
      )}
    >
      {withDot && <span aria-hidden>{emoji}</span>}
      {label.toUpperCase()}
    </Badge>
  );
}

export function ConfidenceBadge({ confidence }: { confidence: "Low" | "Medium" | "High" | null | undefined }) {
  if (!confidence) return <span className="text-[10px] text-muted">Confidence N/A</span>;
  const color =
    confidence === "High" ? "text-bull" : confidence === "Medium" ? "text-warn" : "text-muted";
  return (
    <span className={cn("inline-flex items-center gap-1 text-[10px] font-semibold", color)} title="Confirmation strength, not a probability of success">
      <span className="flex gap-0.5" aria-hidden>
        {[1, 2, 3].map((i) => (
          <span
            key={i}
            className={cn(
              "h-2.5 w-1 rounded-sm",
              (confidence === "High" ? i <= 3 : confidence === "Medium" ? i <= 2 : i <= 1)
                ? "bg-current"
                : "bg-line",
            )}
          />
        ))}
      </span>
      {confidence} confidence
    </span>
  );
}

export function PriceChange({ value, className }: { value: number | null | undefined; className?: string }) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return <span className={cn("text-xs text-muted", className)}>N/A</span>;
  }
  const positive = value >= 0;
  return (
    <span
      className={cn(
        "mono text-xs font-semibold",
        positive ? "text-bull" : "text-bear",
        className,
      )}
    >
      {formatPct(value)}
    </span>
  );
}
