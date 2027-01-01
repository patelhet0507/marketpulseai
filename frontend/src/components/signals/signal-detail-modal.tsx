import { useEffect, useMemo, useRef, useState } from "react";
import { createChart, ColorType, CrosshairMode, type UTCTimestamp } from "lightweight-charts";
import { Info, TrendingUp } from "lucide-react";
import { Modal } from "@/components/feedback/modal";
import { DataStatusBadge, SignalBadge, ConfidenceBadge, PriceChange } from "@/components/market/badges";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { signalsApi, formatPrice, formatNumber, formatTime, type SignalDetail } from "@/lib/market-tools";
import { describeError } from "@/lib/errors";
import { useToast } from "@/components/feedback/toast";
import { cn } from "@/lib/utils";

const TIMEFRAMES = ["1m", "5m", "15m", "30m", "1h", "1d"];

function SignalChart({ detail }: { detail: SignalDetail }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const candles = detail.snapshot.candles ?? [];

  useEffect(() => {
    const el = ref.current;
    if (!el || candles.length === 0) return;
    const chart = createChart(el, {
      height: 280,
      layout: {
        background: { type: ColorType.Solid, color: "transparent" },
        textColor: "#8b98b3",
        fontFamily: "JetBrains Mono, ui-monospace, monospace",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: "rgba(255,255,255,0.03)" },
        horzLines: { color: "rgba(255,255,255,0.03)" },
      },
      rightPriceScale: { borderColor: "#1c2942" },
      timeScale: { borderColor: "#1c2942", timeVisible: true, secondsVisible: false },
      crosshair: { mode: CrosshairMode.Normal },
      width: el.clientWidth,
    });
    const series = chart.addCandlestickSeries({
      upColor: "#2fd6a0", downColor: "#ff5f7e", borderVisible: false,
      wickUpColor: "#2fd6a0", wickDownColor: "#ff5f7e", priceLineVisible: false,
    });
    series.setData(
      candles.map((c) => ({
        time: Math.floor(new Date(c.timestamp).getTime() / 1000) as UTCTimestamp,
        open: c.open, high: c.high, low: c.low, close: c.close,
      })),
    );
    const volume = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol" });
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.85, bottom: 0 } });
    volume.setData(
      candles.map((c) => ({
        time: Math.floor(new Date(c.timestamp).getTime() / 1000) as UTCTimestamp,
        value: c.volume ?? 0,
        color: c.close >= c.open ? "rgba(47,214,160,0.25)" : "rgba(255,95,126,0.25)",
      })),
    );
    chart.timeScale().fitContent();
    const observer = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w) chart.applyOptions({ width: w });
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
      chart.remove();
    };
  }, [candles]);

  if (candles.length === 0) {
    return (
      <div className="flex h-[200px] items-center justify-center rounded-lg border border-dashed border-line text-xs text-muted">
        No closed candles available for this timeframe.
      </div>
    );
  }
  return <div ref={ref} className="w-full" />;
}

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-line/70 bg-bg/40 px-3 py-2">
      <p className="text-[10px] uppercase tracking-wider text-muted" title={hint}>{label}</p>
      <p className="mono mt-0.5 text-sm font-semibold text-ink">{value}</p>
    </div>
  );
}

export function SignalDetailModal({
  instrumentId,
  ticker,
  onClose,
}: {
  instrumentId: string | null;
  ticker?: string;
  onClose: () => void;
}) {
  const toast = useToast();
  const [timeframe, setTimeframe] = useState("5m");
  const [detail, setDetail] = useState<SignalDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!instrumentId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    signalsApi
      .detail(instrumentId, timeframe)
      .then((data) => !cancelled && setDetail(data))
      .catch((err) => {
        if (cancelled) return;
        const desc = describeError(err, { area: "signals", action: "load signal detail" });
        setError(desc.message);
        toast.error(desc.title, desc.message);
      })
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [instrumentId, timeframe]);

  const values = detail?.snapshot.values ?? {};
  const signal = detail?.signal;
  const dailyChanges = useMemo(() => {
    const bars = detail?.daily_bars ?? [];
    const change = (n: number) =>
      bars.length > n && bars[bars.length - 1 - n]?.close
        ? ((bars[bars.length - 1].close / bars[bars.length - 1 - n].close) - 1) * 100
        : null;
    return { d5: change(5), d20: change(20) };
  }, [detail]);

  return (
    <Modal
      open={instrumentId !== null}
      onClose={onClose}
      size="xl"
      title={detail ? `${detail.name} · ${detail.ticker}` : ticker ?? "Stock signal"}
      description={detail ? `${detail.exchange} · ${detail.sector ?? "Equity"}` : "Loading signal…"}
    >
      {loading && !detail && (
        <div className="space-y-3">
          <Skeleton className="h-8 w-2/3" />
          <Skeleton className="h-[280px] w-full" />
          <Skeleton className="h-20 w-full" />
        </div>
      )}
      {error && !detail && <ErrorState message={error} onRetry={() => setTimeframe((t) => t)} />}
      {detail && signal && (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-2.5">
            <SignalBadge label={signal.label} tone={signal.tone} size="lg" />
            <ConfidenceBadge confidence={signal.confidence} />
            <DataStatusBadge status={detail.snapshot.data_status} />
            <span className="text-[11px] text-muted">Updated {formatTime(detail.snapshot.observed_at)}</span>
            <div className="ml-auto flex items-baseline gap-2">
              <span className="mono text-2xl font-bold text-ink">{formatPrice(values.ltp as number | null)}</span>
              <PriceChange value={values.pct_change as number | null} className="text-sm" />
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {TIMEFRAMES.map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => setTimeframe(tf)}
                className={cn(
                  "focus-ring rounded-md border px-2.5 py-1 text-[11px] font-semibold uppercase transition-colors",
                  timeframe === tf
                    ? "border-accent/50 bg-accent/15 text-accent"
                    : "border-line bg-panel2 text-muted hover:text-ink",
                )}
              >
                {tf}
              </button>
            ))}
          </div>

          <SignalChart detail={detail} />

          <div className="rounded-xl border border-accent/25 bg-accent/5 p-4">
            <p className="flex items-start gap-2 text-sm leading-6 text-ink">
              <Info className="mt-1 h-4 w-4 shrink-0 text-accent" />
              {signal.summary}
            </p>
          </div>

          <div>
            <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-muted">Why this signal?</h3>
            {signal.reasons.length === 0 ? (
              <p className="text-xs text-muted">Not enough confirmed observations to explain a directional signal.</p>
            ) : (
              <ul className="space-y-2">
                {signal.reasons.map((reason, i) => (
                  <li key={`${reason.key}-${i}`} className="flex items-start gap-2.5 text-xs leading-5 text-ink/90">
                    <TrendingUp className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                    {reason.text}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Metric label="VWAP" value={formatNumber(values.vwap as number | null)} hint="Volume weighted average price" />
            <Metric label="RSI (14)" value={formatNumber(values.rsi as number | null, 1)} hint="Momentum oscillator" />
            <Metric label="EMA 9 / 21" value={`${formatNumber(values.ema9 as number | null, 1)} / ${formatNumber(values.ema21 as number | null, 1)}`} />
            <Metric label="Rel. Volume" value={values.relative_volume != null ? `${formatNumber(values.relative_volume as number, 2)}x` : "N/A"} />
            <Metric label="Prev Day High" value={formatNumber(values.prev_day_high as number | null)} />
            <Metric label="Prev Day Low" value={formatNumber(values.prev_day_low as number | null)} />
            <Metric label="ATR %" value={values.atr_pct != null ? `${formatNumber(values.atr_pct as number, 2)}%` : "N/A"} />
            <Metric label="Day Range Pos." value={values.range_position_pct != null ? `${formatNumber(values.range_position_pct as number, 0)}%` : "N/A"} />
          </div>

          {(dailyChanges.d5 !== null || dailyChanges.d20 !== null) && (
            <div className="flex flex-wrap gap-4 rounded-lg border border-line/70 bg-bg/30 px-4 py-2.5 text-xs">
              <span className="text-muted">Daily trend (stored bars):</span>
              <span>5D <PriceChange value={dailyChanges.d5} /></span>
              <span>20D <PriceChange value={dailyChanges.d20} /></span>
            </div>
          )}

          {detail.signal_history.length > 0 && (
            <div>
              <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-muted">Recent signal history</h3>
              <div className="flex flex-wrap gap-1.5">
                {detail.signal_history.slice(-12).map((h) => (
                  <span
                    key={h.timestamp}
                    title={`${new Date(h.timestamp).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })} · ${h.confidence ?? "N/A"} confidence`}
                    className={cn(
                      "rounded-md border px-2 py-1 text-[10px] font-semibold",
                      h.tone === "bull" && "border-bull/30 bg-bull/10 text-bull",
                      h.tone === "bear" && "border-bear/30 bg-bear/10 text-bear",
                      h.tone === "warn" && "border-warn/30 bg-warn/10 text-warn",
                      h.tone === "info" && "border-info/30 bg-info/10 text-info",
                      (!h.tone || h.tone === "neutral") && "border-line bg-white/5 text-muted",
                    )}
                  >
                    {formatTime(h.timestamp)} · {h.label}
                  </span>
                ))}
              </div>
            </div>
          )}

          {detail.indicator_guide?.length > 0 && (
            <details className="group rounded-xl border border-line/70 bg-bg/30 px-4 py-3">
              <summary className="flex cursor-pointer list-none items-center justify-between text-xs font-bold uppercase tracking-wider text-muted focus-ring rounded">
                What do these indicators mean?
                <span className="text-accent transition-transform group-open:rotate-180">▾</span>
              </summary>
              <dl className="mt-3 space-y-2.5">
                {detail.indicator_guide.map((g) => (
                  <div key={g.key}>
                    <dt className="text-[11px] font-bold text-ink">{g.name}</dt>
                    <dd className="mt-0.5 text-[11px] leading-5 text-muted">{g.simple}</dd>
                  </div>
                ))}
              </dl>
            </details>
          )}

          <p className="rounded-lg bg-bg/50 px-3 py-2 text-[10px] leading-4 text-muted">{detail.disclaimer}</p>
        </div>
      )}
    </Modal>
  );
}
