import { type ReactNode } from "react";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";

const TONES = {
  default: "text-ink",
  bull: "text-bull",
  bear: "text-bear",
  warn: "text-warn",
  info: "text-info",
} as const;

export function StatCard({
  label,
  value,
  hint,
  tone = "default",
  icon,
  className,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: keyof typeof TONES;
  icon?: ReactNode;
  className?: string;
}) {
  return (
    <Card className={cn("px-4 py-3", className)}>
      <div className="flex items-center justify-between gap-2">
        <p className="text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</p>
        {icon ? <span className="text-muted">{icon}</span> : null}
      </div>
      <p className={cn("mono mt-2 text-xl font-semibold tracking-tight", TONES[tone])}>{value}</p>
      {hint ? <p className="mt-1 text-[11px] leading-4 text-muted">{hint}</p> : null}
    </Card>
  );
}
