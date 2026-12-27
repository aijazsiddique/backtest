import { useEffect, useRef } from "react";
import {
  CandlestickSeries, ColorType, createChart, createSeriesMarkers, HistogramSeries, IChartApi, LineSeries, UTCTimestamp,
} from "lightweight-charts";

const base = {
  layout: { background: { type: ColorType.Solid, color: "#111827" }, textColor: "#8b98ab", fontSize: 11 },
  grid: { vertLines: { color: "#1b2536" }, horzLines: { color: "#1b2536" } },
  rightPriceScale: { borderColor: "#243044" },
  timeScale: { borderColor: "#243044", timeVisible: true, secondsVisible: false },
  crosshair: { mode: 0 },
  autoSize: true,
};

// lightweight-charts shows UTC; shift IST wall-clock timestamps so the axis reads Indian market time
const IST_SHIFT = 0;
const t = (x: number) => (x + IST_SHIFT) as UTCTimestamp;
const isoToSec = (s: string) => Math.floor(Date.parse(s.replace(" ", "T") + "Z") / 1000);

export type Candle = { time: number; open: number; high: number; low: number; close: number };
export type Marker = { time: string; position: "aboveBar" | "belowBar"; color: string; shape: "arrowUp" | "arrowDown" | "circle"; text: string };

function useChart(build: (c: IChartApi) => void, deps: any[], small = false) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = createChart(ref.current, base as any);
    build(chart);
    chart.timeScale().fitContent();
    return () => chart.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return <div ref={ref} className={"chart" + (small ? " small" : "")} />;
}

/** Candles from the API are IST wall-clock seconds labelled as UTC by the server, so they display as IST. */
export function CandleChart({ candles, markers = [], lines = [], small = false }: {
  candles: Candle[]; markers?: Marker[]; lines?: { price: number; color: string; title: string }[]; small?: boolean;
}) {
  return useChart((c) => {
    const s = c.addSeries(CandlestickSeries, {
      upColor: "#34d399", downColor: "#f87171", borderVisible: false, wickUpColor: "#34d399", wickDownColor: "#f87171",
    });
    s.setData(candles.map((k) => ({ ...k, time: t(k.time) })));
    if (markers.length) {
      createSeriesMarkers(s, markers
        .map((m) => ({ ...m, time: t(isoToSec(m.time)) }))
        .sort((a, b) => (a.time as number) - (b.time as number)) as any);
    }
    for (const l of lines) s.createPriceLine({ price: l.price, color: l.color, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: l.title });
  }, [candles, markers, lines], small);
}

export function EquityChart({ points }: { points: { time: string; equity: number }[] }) {
  return useChart((c) => {
    const s = c.addSeries(LineSeries, { color: "#34d399", lineWidth: 2 });
    const seen = new Set<number>();
    const data = [];
    for (const p of points) {
      let sec = isoToSec(p.time);
      while (seen.has(sec)) sec += 1;
      seen.add(sec);
      data.push({ time: t(sec), value: p.equity });
    }
    s.setData(data.sort((a, b) => (a.time as number) - (b.time as number)));
    s.createPriceLine({ price: 0, color: "#475569", lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" });
  }, [points], true);
}

export function BarsChart({ rows }: { rows: { label: string; value: number }[] }) {
  return useChart((c) => {
    const s = c.addSeries(HistogramSeries, {});
    s.setData(rows.map((r, i) => ({ time: t(i * 86400 * 31), value: r.value, color: r.value >= 0 ? "#34d399" : "#f87171" })));
    c.applyOptions({ timeScale: { tickMarkFormatter: (x: number) => rows[Math.round(x / (86400 * 31))]?.label ?? "" } } as any);
  }, [rows], true);
}
