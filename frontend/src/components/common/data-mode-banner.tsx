import { AlertTriangle, FlaskConical } from "lucide-react";
import type { DataMode } from "@/lib/types";

export function DataModeBanner({ mode, context }: { mode?: DataMode | string | null; context?: string }) {
  if (!mode || mode === "live") return null;
  const demo = mode === "demo";
  return (
    <div className="flex items-start gap-2.5 rounded-lg border border-warn/30 bg-warn/5 px-3.5 py-2.5 text-xs text-warn">
      {demo ? <FlaskConical className="mt-0.5 h-4 w-4 shrink-0" /> : <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />}
      <div>
        <span className="font-semibold">{demo ? "Demo data" : "Mixed data"}.</span>{" "}
        {demo
          ? "Everything shown here is clearly-labelled synthetic data. It is excluded from real model evaluation."
          : "Some items are synthetic demo data. Synthetic outcomes never enter real model evaluation."}{" "}
        {context ? <span className="text-warn/80">{context}</span> : null}
      </div>
    </div>
  );
}
