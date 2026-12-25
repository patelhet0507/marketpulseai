import {
  ColorType,
  CrosshairMode,
  createChart,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef } from "react";
import type { PriceBar } from "@/lib/types";

export function PriceChart({ bars, height = 320 }: { bars: PriceBar[]; height?: number }) {
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || bars.length === 0) return;

    const chart = createChart(container, {
      height,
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
      timeScale: { borderColor: "#1c2942", timeVisible: false },
      crosshair: { mode: CrosshairMode.Normal },
      width: container.clientWidth,
    });

    const candles = chart.addCandlestickSeries({
      upColor: "#2fd6a0",
      downColor: "#ff5f7e",
      borderVisible: false,
      wickUpColor: "#2fd6a0",
      wickDownColor: "#ff5f7e",
      priceLineVisible: false,
    });
    candles.setData(
      bars.map((bar) => ({
        time: (Math.floor(new Date(bar.timestamp).getTime() / 1000) as UTCTimestamp),
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      })),
    );

    const volume = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
    });
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    volume.setData(
      bars.map((bar) => ({
        time: (Math.floor(new Date(bar.timestamp).getTime() / 1000) as UTCTimestamp),
        value: bar.volume ?? 0,
        color: bar.is_synthetic ? "rgba(242,181,68,0.30)" : "rgba(79,140,255,0.25)",
      })),
    );

    chart.timeScale().fitContent();
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (width) chart.applyOptions({ width });
    });
    observer.observe(container);

    return () => {
      observer.disconnect();
      chart.remove();
    };
  }, [bars, height]);

  if (bars.length === 0) {
    return (
      <div
        className="flex items-center justify-center rounded-lg border border-dashed border-line text-xs text-muted"
        style={{ height }}
      >
        No stored price bars for this instrument.
      </div>
    );
  }
  return (
    <div
      ref={containerRef}
      className="w-full"
      style={{ height }}
      role="img"
      aria-label={`Candlestick price chart with volume, ${bars.length} daily bars from ${bars[0]?.source ?? "unknown source"}`}
    />
  );
}
