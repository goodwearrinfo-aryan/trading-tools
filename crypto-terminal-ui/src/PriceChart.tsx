"use client";

import { useEffect, useRef, useState } from "react";
import type { Coin, Candle } from "./types";
import { fmtUsd, fmtPct, pctClass } from "./format";

const INTERVALS = ["15m", "1h", "4h", "1d", "1w"] as const;
type Interval = (typeof INTERVALS)[number];

export type PriceChartProps = {
  /** Coin shown in the header. */
  coin: Coin | null;
  /** Static candle data. Takes precedence over fetchCandles. */
  candles?: Candle[];
  /** Async loader called when the coin or interval changes. */
  fetchCandles?: (coinId: string, interval: Interval) => Promise<Candle[]>;
};

/** Deterministic demo candles seeded from the coin id so previews are stable. */
function demoCandles(coin: Coin, n = 120): Candle[] {
  let seed = 0;
  for (const ch of coin.id) seed = (seed * 31 + ch.charCodeAt(0)) >>> 0;
  const rand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 0xffffffff;
  };
  const out: Candle[] = [];
  let price = coin.price * 0.92;
  const now = Math.floor(Date.now() / 1000);
  for (let i = 0; i < n; i++) {
    const drift = (coin.price - price) * 0.02;
    const vol = coin.price * 0.012;
    const open = price;
    const close = open + drift + (rand() - 0.5) * vol;
    const high = Math.max(open, close) + rand() * vol * 0.5;
    const low = Math.min(open, close) - rand() * vol * 0.5;
    out.push({ time: now - (n - i) * 3600, open, high, low, close, volume: rand() * 1e6 });
    price = close;
  }
  return out;
}

export default function PriceChart({ coin, candles: candlesProp, fetchCandles }: PriceChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<any>(null);
  const seriesRef = useRef<any>(null);
  const seriesKind = useRef<"candles" | "line" | null>(null);
  const candlesRef = useRef<Candle[]>([]);
  const [interval, setIntervalState] = useState<Interval>("1h");
  const [type, setType] = useState<"candles" | "line">("candles");
  const [candles, setCandles] = useState<Candle[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  function applyData(series: any, kind: "candles" | "line", data: Candle[]) {
    if (!series || data.length === 0) return;
    if (kind === "candles") {
      series.setData(
        data.map((c) => ({
          time: c.time as any,
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
        }))
      );
    } else {
      series.setData(data.map((c) => ({ time: c.time as any, value: c.close })));
    }
    chartRef.current?.timeScale().fitContent();
  }

  // Create / recreate the chart when the series type changes.
  useEffect(() => {
    let disposed = false;

    (async () => {
      const lib = await import("lightweight-charts");
      if (disposed || !containerRef.current) return;

      if (chartRef.current) {
        chartRef.current.remove();
        chartRef.current = null;
        seriesRef.current = null;
      }

      const chart = lib.createChart(containerRef.current, {
        layout: {
          background: { color: "#0a0c0f" },
          textColor: "#5b6b7c",
          fontFamily: "var(--font-mono)",
        },
        grid: {
          vertLines: { color: "#11161c" },
          horzLines: { color: "#11161c" },
        },
        rightPriceScale: { borderColor: "#1c2530" },
        timeScale: { borderColor: "#1c2530", timeVisible: true, secondsVisible: false },
        crosshair: { mode: 0 },
        autoSize: true,
      });
      chartRef.current = chart;

      if (type === "candles") {
        seriesRef.current = chart.addCandlestickSeries({
          upColor: "#00e08a",
          downColor: "#ff3b5c",
          borderUpColor: "#00e08a",
          borderDownColor: "#ff3b5c",
          wickUpColor: "#00e08a",
          wickDownColor: "#ff3b5c",
        });
      } else {
        seriesRef.current = chart.addAreaSeries({
          lineColor: "#22d3ee",
          topColor: "rgba(34,211,238,0.25)",
          bottomColor: "rgba(34,211,238,0.02)",
          lineWidth: 2,
        });
      }
      seriesKind.current = type;
      applyData(seriesRef.current, type, candlesRef.current);
    })();

    return () => {
      disposed = true;
      if (chartRef.current) {
        chartRef.current.remove();
        chartRef.current = null;
        seriesRef.current = null;
      }
    };
  }, [type]);

  // Load candles when the coin or interval changes: prop > callback > demo data.
  useEffect(() => {
    if (!coin) return;
    let cancelled = false;
    setErr(null);

    if (candlesProp && candlesProp.length > 0) {
      candlesRef.current = candlesProp;
      setCandles(candlesProp);
      return;
    }

    if (fetchCandles) {
      setLoading(true);
      fetchCandles(coin.id, interval)
        .then((data) => {
          if (cancelled) return;
          candlesRef.current = data;
          setCandles(data);
        })
        .catch((e) => !cancelled && setErr(String(e)))
        .finally(() => !cancelled && setLoading(false));
      return () => {
        cancelled = true;
      };
    }

    const demo = demoCandles(coin);
    candlesRef.current = demo;
    setCandles(demo);
  }, [coin, interval, candlesProp, fetchCandles]);

  // Push data into the series (only if the series kind matches current type).
  useEffect(() => {
    if (!seriesRef.current || seriesKind.current !== type) return;
    applyData(seriesRef.current, type, candles);
  }, [candles, type]);

  const last = candles[candles.length - 1]?.close ?? coin?.price ?? null;

  return (
    <div className="flex flex-col h-full">
      <div className="flex items-center justify-between px-3 py-1.5 border-b border-term-border bg-term-panel2">
        <div className="flex items-center gap-2 min-w-0">
          {coin && (
            <>
              <img src={coin.image} alt="" width={18} height={18} className="rounded-full" />
              <span className="font-bold text-term-text">{coin.symbol}</span>
              <span className="text-term-dim text-xs truncate">{coin.name}</span>
              <span className="font-semibold tabular-nums ml-1">{fmtUsd(last)}</span>
              <span className={`text-xs tabular-nums ${pctClass(coin.change24h)}`}>
                {fmtPct(coin.change24h)}
              </span>
            </>
          )}
        </div>
        <div className="flex items-center gap-1">
          <div className="flex border border-term-border">
            {INTERVALS.map((iv) => (
              <button
                key={iv}
                onClick={() => setIntervalState(iv)}
                className={`px-2 py-0.5 text-[11px] ${
                  interval === iv
                    ? "bg-term-amber text-black font-semibold"
                    : "text-term-dim hover:text-term-text"
                }`}
              >
                {iv}
              </button>
            ))}
          </div>
          <div className="flex border border-term-border ml-1">
            {(["candles", "line"] as const).map((t) => (
              <button
                key={t}
                onClick={() => setType(t)}
                className={`px-2 py-0.5 text-[11px] ${
                  type === t
                    ? "bg-term-cyan text-black font-semibold"
                    : "text-term-dim hover:text-term-text"
                }`}
              >
                {t === "candles" ? "CNDL" : "LINE"}
              </button>
            ))}
          </div>
        </div>
      </div>
      <div className="relative flex-1 min-h-[260px]">
        <div ref={containerRef} className="absolute inset-0" />
        {loading && (
          <div className="absolute top-2 left-3 text-[11px] text-term-amber blink">
            loading {coin?.symbol}…
          </div>
        )}
        {err && (
          <div className="absolute inset-0 flex items-center justify-center text-term-red text-xs">
            chart unavailable for {coin?.symbol} ({err})
          </div>
        )}
      </div>
    </div>
  );
}
