import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { LeaderboardRow } from "@/lib/types";
import { formatPercent, titleCase } from "@/lib/utils";

export function LeaderboardTable({ rows, compact = false }: { rows: LeaderboardRow[]; compact?: boolean }) {
  if (rows.length === 0) {
    return (
      <p className="px-4 py-6 text-center text-xs text-muted">
        No evaluated predictions yet. Outcomes must be evaluated before a model can appear here.
      </p>
    );
  }
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Model</TableHead>
          <TableHead>H</TableHead>
          <TableHead className="text-right">Eval</TableHead>
          <TableHead className="text-right">Acc</TableHead>
          {!compact ? <TableHead className="text-right">Bal. acc</TableHead> : null}
          <TableHead className="text-right">Brier</TableHead>
          {!compact ? <TableHead className="text-right">ECE</TableHead> : null}
          <TableHead className="text-right">Synth</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={`${row.model_id}-${row.horizon_days}`}>
            <TableCell>
              <p className="text-xs font-medium">{row.model_name}</p>
              <p className="text-[10px] text-muted">
                v{row.model_version}
                {row.note ? <span className="ml-1 text-warn">· {row.note}</span> : null}
              </p>
            </TableCell>
            <TableCell className="mono text-xs">{row.horizon_days ?? "all"}d</TableCell>
            <TableCell className="mono text-right text-xs">{row.evaluated}</TableCell>
            <TableCell className="mono text-right text-xs">{row.accuracy != null ? formatPercent(row.accuracy) : "—"}</TableCell>
            {!compact ? (
              <TableCell className="mono text-right text-xs">
                {row.balanced_accuracy != null ? formatPercent(row.balanced_accuracy) : "—"}
              </TableCell>
            ) : null}
            <TableCell className="mono text-right text-xs">{row.brier_score?.toFixed(3) ?? "—"}</TableCell>
            {!compact ? (
              <TableCell className="mono text-right text-xs">
                {row.calibration_error?.toFixed(3) ?? "—"}
              </TableCell>
            ) : null}
            <TableCell className="text-right text-[10px] text-warn">{row.synthetic_evaluated || "—"}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export function MetricChip({ label, value }: { label: string; value: number | null | undefined }) {
  return (
    <div className="rounded-lg border border-line bg-panel2 px-2.5 py-1.5">
      <p className="text-[9px] uppercase tracking-wider text-muted">{label}</p>
      <p className="mono text-xs font-medium">{value != null ? formatPercent(value) : "—"}</p>
    </div>
  );
}

export function ModelName({ name, version }: { name: string; version: string }) {
  return (
    <span>
      {titleCase(name)} <span className="text-muted">v{version}</span>
    </span>
  );
}
