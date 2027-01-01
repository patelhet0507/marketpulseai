import { useEffect, useMemo, useRef, useState } from "react";
import { createChart, ColorType, CrosshairMode, type UTCTimestamp } from "lightweight-charts";
import { BellPlus, CheckCircle2, CircleDashed, XCircle } from "lucide-react";
import { Modal } from "@/components/feedback/modal";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { DataStatusBadge } from "@/components/market/badges";
import { useToast } from "@/components/feedback/toast";
import { describeError } from "@/lib/errors";
import { cn } from "@/lib/utils";
import {
  scalperApi,
  formatPrice,
  formatNumber,
  formatDateTime,
  type ScoreResult,
} from "@/lib/market-tools";

interface ScalperDetail {
  instrument_id: string;
  ticker: string;
  name: string;
  exchange: string;
  timeframe: string;
  data_status: string;
  stale: boolean;
  observed_at: string | null;
  values: Record<string, number | null>;
  candles: { timestamp: string; open: number; high: number; low: number; close: number; volume: number | null }[];
  score: ScoreResult;
  fundamentals: Record<string, unknown>;
  signals: { name: string; value: number | null }[];
  historical: { change_5d_pct: number | null; change_20d_pct: number | null; data_status: string };
  disclaimer: string;
}

const ALERT_KINDS = [
  { value: "price_above", label: "Price rises above", needsValue: true, suffix: "₹" },
  { value: "price_below", label: "Price falls below", needsValue: true, suffix: "₹" },
  { value: "rsi_above", label: "RSI rises above", needsValue: true, suffix: "" },
  { value: "rsi_below", label: "RSI falls below", needsValue: true, suffix: "" },
  { value: "volume_spike", label: "Relative volume above", needsValue: true, suffix: "x" },
  { value: "breakout", label: "Breakout above prior high", needsValue: false, suffix: "" },
  { value: "breakdown", label: "Breakdown below prior low", needsValue: false, suffix: "" },
  { value: "macd_bullish_cross", label: "MACD bullish crossover", needsValue: false, suffix: "" },
  { value: "macd_bearish_cross", label: "MACD bearish crossover", needsValue: false, suffix: "" },
  { value: "vwap_cross_up", label: "VWAP cross above", needsValue: false, suffix: "" },
];

function MiniChart({ candles }: { candles: ScalperDetail["candles"] }) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || candles.length === 0) return;
    const chart = createChart(el, {
      height: 260,
      layout: {
        background: { type: ColorType.Solid, color: "transparent" },
        textColor: "#8b98b3",
        fontFamily: "JetBrains Mono, ui-monospace, monospace",
        fontSize: 10,
      },
      grid: { vertLines: { color: "rgba(255,255,255,0.03)" }, horzLines: { color: "rgba(255,255,255,0.03)" } },
      rightPriceScale: { borderColor: "#1c2942" },
      timeScale: { borderColor: "#1c2942", timeVisible: true, secondsVisible: false },
      crosshair: { mode: CrosshairMode.Normal },
      width: el.clientWidth,
    });
    const cs = chart.addCandlestickSeries({
      upColor: "#2fd6a0", downColor: "#ff5f7e", borderVisible: false,
      wickUpColor: "#2fd6a0", wickDownColor: "#ff5f7e", priceLineVisible: false,
    });
    cs.setData(candles.map((c) => ({
      time: Math.floor(new Date(c.timestamp).getTime() / 1000) as UTCTimestamp,
      open: c.open, high: c.high, low: c.low, close: c.close,
    })));
    const vol = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "v" });
    vol.priceScale().applyOptions({ scaleMargins: { top: 0.85, bottom: 0 } });
    vol.setData(candles.map((c) => ({
      time: Math.floor(new Date(c.timestamp).getTime() / 1000) as UTCTimestamp,
      value: c.volume ?? 0,
      color: c.close >= c.open ? "rgba(47,214,160,0.25)" : "rgba(255,95,126,0.25)",
    })));
    chart.timeScale().fitContent();
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w) chart.applyOptions({ width: w });
    });
    ro.observe(el);
    return () => { ro.disconnect(); chart.remove(); };
  }, [candles]);
  if (candles.length === 0) {
    return <div className="flex h-[200px] items-center justify-center rounded-lg border border-dashed border-line text-xs text-muted">No closed candles available.</div>;
  }
  return <div ref={ref} />;
}

function ScoreRing({ score }: { score: ScoreResult }) {
  const value = score.score;
  const color = value == null ? "text-muted" : value >= 65 ? "text-bull" : value >= 45 ? "text-warn" : "text-bear";
  return (
    <div className="flex items-center gap-4">
      <div className={cn("flex h-16 w-16 shrink-0 flex-col items-center justify-center rounded-2xl border bg-bg/50", value == null ? "border-line" : value >= 65 ? "border-bull/40" : value >= 45 ? "border-warn/40" : "border-bear/40")}>
        <span className={cn("mono text-xl font-bold leading-none", color)}>{value == null ? "N/A" : value.toFixed(0)}</span>
        <span className="mt-0.5 text-[8px] uppercase tracking-wider text-muted">/ 100</span>
      </div>
      <div>
        <p className="text-sm font-bold text-ink">{score.label}</p>
        <p className="mt-0.5 text-[11px] leading-4 text-muted">{score.reason}</p>
      </div>
    </div>
  );
}

export function ScalperDetailModal({
  instrumentId,
  ticker,
  onClose,
  onAlertCreated,
}: {
  instrumentId: string | null;
  ticker?: string;
  onClose: () => void;
  onAlertCreated?: () => void;
}) {
  const toast = useToast();
  const [detail, setDetail] = useState<ScalperDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [timeframe, setTimeframe] = useState("5m");
  const [kind, setKind] = useState("price_above");
  const [threshold, setThreshold] = useState("");
  const [severity, setSeverity] = useState<"INFO" | "WARNING" | "CRITICAL">("WARNING");
  const [cooldown, setCooldown] = useState(15);
  const [savingAlert, setSavingAlert] = useState(false);

  useEffect(() => {
    if (!instrumentId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    scalperApi
      .stock(instrumentId, timeframe)
      .then((data) => !cancelled && setDetail(data as unknown as ScalperDetail))
      .catch((err) => {
        if (cancelled) return;
        const d = describeError(err, { area: "scalper" });
        setError(d.message);
      })
      .finally(() => !cancelled && setLoading(false));
    return () => { cancelled = true; };
  }, [instrumentId, timeframe]);

  const selectedKind = useMemo(() => ALERT_KINDS.find((k) => k.value === kind)!, [kind]);

  const createAlert = async () => {
    if (!instrumentId) return;
    const needsValue = selectedKind.needsValue;
    const value = Number(threshold);
    if (needsValue && (!threshold || Number.isNaN(value))) {
      toast.warning("Threshold required", "Enter a numeric threshold for this alert.");
      return;
    }
    setSavingAlert(true);
    try {
      await scalperApi.createAlert({
        name: `${ticker ?? detail?.ticker ?? "Stock"} · ${selectedKind.label}${needsValue ? ` ${value}` : ""}`,
        kind,
        instrument_id: instrumentId,
        params: needsValue ? { value } : {},
        severity,
        cooldown_minutes: cooldown,
        enabled: true,
      });
      toast.success("Alert rule created", "It is evaluated on demand and via the scheduler; Telegram delivery follows your link settings.");
      setThreshold("");
      onAlertCreated?.();
    } catch (err) {
      const d = describeError(err, { area: "scalper", action: "create alert" });
      toast.error(d.title, d.message);
    } finally {
      setSavingAlert(false);
    }
  };

  const v = detail?.values ?? {};
  const fund = (detail?.fundamentals ?? {}) as Record<string, number | string | null>;

  return (
    <Modal
      open={instrumentId !== null}
      onClose={onClose}
      size="xl"
      title={detail ? `${detail.name} · ${detail.ticker}` : ticker ?? "Scalper detail"}
      description={detail ? `${detail.exchange} · ${detail.timeframe} · closed-candle indicators` : "Loading…"}
    >
      {loading && !detail && (
        <div className="space-y-3">
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-[260px] w-full" />
          <Skeleton className="h-24 w-full" />
        </div>
      )}
      {error && <p className="rounded-lg border border-bear/30 bg-bear/10 px-4 py-3 text-xs text-bear">{error}</p>}
      {detail && (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <ScoreRing score={detail.score} />
            <div className="flex items-center gap-2">
              <DataStatusBadge status={detail.data_status} />
              <span className="text-[10px] text-muted">{formatDateTime(detail.observed_at)}</span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <span className="mono text-2xl font-bold text-ink">{formatPrice(v.ltp ?? null)}</span>
            <span className={cn("mono text-sm font-semibold", (v.pct_change ?? 0) >= 0 ? "text-bull" : "text-bear")}>
              {v.pct_change != null ? `${(v.pct_change as number) >= 0 ? "+" : ""}${formatNumber(v.pct_change as number, 2)}%` : "N/A"}
            </span>
            <div className="ml-auto flex gap-1">
              {["1m", "5m", "15m", "1h", "1d"].map((tf) => (
                <button
                  key={tf}
                  type="button"
                  onClick={() => setTimeframe(tf)}
                  className={cn(
                    "rounded-md border px-2 py-1 text-[10px] font-bold uppercase focus-ring",
                    timeframe === tf ? "border-accent/50 bg-accent/15 text-accent" : "border-line bg-panel2 text-muted hover:text-ink",
                  )}
                >
                  {tf}
                </button>
              ))}
            </div>
          </div>

          <MiniChart candles={detail.candles} />

          {/* Score breakdown */}
          <section>
            <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-muted">Score breakdown (explainable)</h3>
            <div className="space-y-1.5">
              {detail.score.breakdown.map((c) => (
                <div key={c.name} className="rounded-lg border border-line/60 bg-bg/30 px-3 py-2">
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span className="font-semibold capitalize text-ink">{c.name.replaceAll("_", " ")}</span>
                    <span className="mono text-muted">
                      {c.score == null ? "N/A" : `${c.score.toFixed(0)}/100`} · w {(c.weight * 100).toFixed(0)}%
                    </span>
                  </div>
                  <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-line/50">
                    <div
                      className={cn("h-full rounded-full", c.score == null ? "bg-line" : c.score >= 65 ? "bg-bull" : c.score >= 40 ? "bg-warn" : "bg-bear")}
                      style={{ width: `${c.score ?? 0}%` }}
                    />
                  </div>
                  <p className="mt-1 text-[10px] leading-4 text-muted">{c.reason}</p>
                </div>
              ))}
            </div>
          </section>

          {/* Indicator grid */}
          <section>
            <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-muted">Indicators</h3>
            <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
              {[
                ["RSI", v.rsi, 1], ["VWAP", v.vwap, 2], ["EMA9", v.ema9, 2], ["EMA21", v.ema21, 2],
                ["Rel Vol", v.relative_volume, 2, "x"], ["ATR%", v.atr_pct, 2, "%"],
                ["Prev High", v.prev_day_high, 2], ["Prev Low", v.prev_day_low, 2],
              ].map(([label, val, digits, suffix]) => (
                <div key={label as string} className="rounded-lg border border-line/60 bg-bg/30 px-2.5 py-1.5">
                  <p className="text-[9px] uppercase tracking-wider text-muted">{label as string}</p>
                  <p className="mono text-xs font-semibold text-ink">
                    {val == null ? "N/A" : `${formatNumber(val as number, digits as number)}${suffix ?? ""}`}
                  </p>
                </div>
              ))}
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {detail.signals.filter((s) => s.value === 1).map((s) => (
                <span key={s.name} className="inline-flex items-center gap-1 rounded-full border border-bull/30 bg-bull/10 px-2 py-0.5 text-[10px] font-semibold text-bull">
                  <CheckCircle2 className="h-3 w-3" /> {s.name.replaceAll("_", " ")}
                </span>
              ))}
              {detail.signals.filter((s) => s.value === 0).slice(0, 4).map((s) => (
                <span key={s.name} className="inline-flex items-center gap-1 rounded-full border border-line bg-white/5 px-2 py-0.5 text-[10px] text-muted">
                  <CircleDashed className="h-3 w-3" /> {s.name.replaceAll("_", " ")}
                </span>
              ))}
            </div>
          </section>

          {/* Fundamentals */}
          <section>
            <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-muted">Fundamentals (operator dataset)</h3>
            {Object.keys(fund).length === 0 ? (
              <p className="flex items-center gap-2 rounded-lg border border-dashed border-line px-3 py-3 text-[11px] text-muted">
                <XCircle className="h-4 w-4" /> No attributed fundamentals imported for this stock. These metrics stay N/A and never pass a filter.
              </p>
            ) : (
              <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-5">
                {(["market_cap_cr", "avg_roe_5y", "avg_opm_5y", "debt_to_equity", "promoter_holding", "fii_holding", "dii_holding", "peg_ratio", "profit_growth_5y", "sales_growth_5y"] as const).map((key) => (
                  <div key={key} className="rounded-lg border border-line/60 bg-bg/30 px-2.5 py-1.5">
                    <p className="text-[9px] uppercase tracking-wider text-muted">{key.replaceAll("_", " ")}</p>
                    <p className="mono text-xs font-semibold text-ink">{fund[key] == null ? "N/A" : String(fund[key])}</p>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Create alert */}
          <section className="rounded-xl border border-warn/25 bg-warn/[0.04] p-3.5">
            <h3 className="mb-2.5 flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-warn">
              <BellPlus className="h-4 w-4" /> Create research alert
            </h3>
            <div className="grid gap-2 sm:grid-cols-[1.4fr_1fr_auto_auto]">
              <select value={kind} onChange={(e) => setKind(e.target.value)} className="h-9 rounded-lg border border-line bg-panel2 px-2 text-xs text-ink focus-ring" aria-label="Alert type">
                {ALERT_KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
              </select>
              {selectedKind.needsValue ? (
                <Input
                  type="number"
                  value={threshold}
                  onChange={(e) => setThreshold(e.target.value)}
                  placeholder={`Threshold ${selectedKind.suffix}`}
                  aria-label="Threshold"
                />
              ) : <div className="hidden sm:block" />}
              <select value={severity} onChange={(e) => setSeverity(e.target.value as typeof severity)} className="h-9 rounded-lg border border-line bg-panel2 px-2 text-xs text-ink focus-ring" aria-label="Severity">
                <option value="INFO">Info</option>
                <option value="WARNING">Warning</option>
                <option value="CRITICAL">Critical</option>
              </select>
              <div className="flex items-center gap-1.5">
                <Input type="number" min={0} max={1440} value={cooldown} onChange={(e) => setCooldown(Number(e.target.value))} className="w-20" aria-label="Cooldown minutes" />
                <span className="text-[10px] text-muted">min</span>
              </div>
            </div>
            <div className="mt-2.5 flex items-center justify-between gap-2">
              <p className="text-[10px] leading-4 text-muted">Deduplicated with a {cooldown}-minute cooldown. Stale data never triggers. Telegram delivery requires a linked account.</p>
              <Button size="sm" onClick={createAlert} disabled={savingAlert} className="shrink-0">
                <BellPlus className="h-4 w-4" /> {savingAlert ? "Saving…" : "Create alert"}
              </Button>
            </div>
          </section>

          <p className="rounded-lg bg-bg/50 px-3 py-2 text-[10px] leading-4 text-muted">{detail.disclaimer}</p>
        </div>
      )}
    </Modal>
  );
}
