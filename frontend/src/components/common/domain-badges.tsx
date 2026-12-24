import { Badge } from "@/components/ui/badge";
import { titleCase } from "@/lib/utils";

export function DirectionBadge({ direction }: { direction: string }) {
  const variant = direction === "bullish" ? "bull" : direction === "bearish" ? "bear" : "default";
  return <Badge variant={variant}>{direction}</Badge>;
}

export function ImpactBadge({ impact }: { impact: string }) {
  const variant =
    impact === "critical" ? "critical" : impact === "high" ? "warn" : impact === "medium" ? "info" : "default";
  return <Badge variant={variant}>{impact} impact</Badge>;
}

export function PriorityBadge({ priority }: { priority: string }) {
  const variant =
    priority === "CRITICAL" ? "critical" : priority === "HIGH" ? "warn" : priority === "MEDIUM" ? "info" : "default";
  return <Badge variant={variant}>{priority}</Badge>;
}

export function StatusBadge({ status }: { status: string }) {
  const normalized = status.toLowerCase();
  const variant =
    normalized.includes("fail") || normalized.includes("error")
      ? "bear"
      : normalized.includes("success") || normalized.includes("healthy") || normalized.includes("sent") || normalized.includes("evaluated")
        ? "bull"
        : normalized.includes("pending") || normalized.includes("waiting") || normalized.includes("running") || normalized.includes("claimed")
          ? "warn"
          : normalized.includes("skip") || normalized.includes("suppress") || normalized.includes("disabled") || normalized.includes("unconfigured")
            ? "outline"
            : "default";
  return <Badge variant={variant}>{titleCase(status)}</Badge>;
}

export function SentimentBadge({ sentiment }: { sentiment: string }) {
  const variant =
    sentiment === "positive" ? "bull" : sentiment === "negative" ? "bear" : sentiment === "mixed" ? "warn" : "default";
  return <Badge variant={variant}>{sentiment}</Badge>;
}

export function SyntheticBadge() {
  return <Badge variant="demo">synthetic</Badge>;
}

export function CalibrationBadge({ calibrated }: { calibrated: boolean }) {
  return calibrated ? <Badge variant="bull">calibrated</Badge> : <Badge variant="outline">uncalibrated</Badge>;
}
