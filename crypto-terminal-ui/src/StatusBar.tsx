"use client";

import { useEffect, useState } from "react";
import type { GlobalStats } from "./types";
import { fmtCompact, fmtPct, pctClass } from "./format";

type FearGreed = { value: number; classification: string } | null;

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline gap-1.5 whitespace-nowrap">
      <span className="text-term-dim text-[10px] uppercase tracking-wider">{label}</span>
      <span className="text-xs font-semibold">{children}</span>
    </div>
  );
}

export default function StatusBar({
  global,
  fearGreed,
  countdown,
  live,
  premium,
}: {
  global: GlobalStats | null;
  fearGreed: FearGreed;
  countdown: number;
  live: boolean;
  premium?: { onChain: boolean; social: boolean };
}) {
  const [clock, setClock] = useState("");
  useEffect(() => {
    const t = setInterval(() => {
      setClock(
        new Date().toLocaleTimeString("en-US", {
          hour12: false,
          timeZone: "UTC",
        }) + " UTC"
      );
    }, 1000);
    return () => clearInterval(t);
  }, []);

  const fgColor =
    fearGreed == null
      ? "text-term-dim"
      : fearGreed.value >= 55
      ? "text-term-green"
      : fearGreed.value <= 45
      ? "text-term-red"
      : "text-term-amber";

  return (
    <div className="crt border-b border-term-border bg-term-panel">
      <div className="flex items-center gap-4 px-3 py-1.5 overflow-x-auto">
        <div className="flex items-center gap-2 pr-3 border-r border-term-border">
          <span className="text-term-amber font-bold tracking-widest text-sm">
            ◆ CRYPTO TERMINAL
          </span>
          <span
            className={`text-[10px] px-1.5 py-0.5 border ${
              live
                ? "border-term-green text-term-green"
                : "border-term-red text-term-red"
            }`}
          >
            <span className={live ? "blink" : ""}>●</span> {live ? "LIVE" : "STALE"}
          </span>
        </div>

        <Stat label="MCAP">
          <span className={pctClass(global?.marketCapChange24h)}>
            ${fmtCompact(global?.totalMarketCap)}
          </span>
        </Stat>
        <Stat label="24H%">
          <span className={pctClass(global?.marketCapChange24h)}>
            {fmtPct(global?.marketCapChange24h)}
          </span>
        </Stat>
        <Stat label="VOL">${fmtCompact(global?.totalVolume)}</Stat>
        <Stat label="BTC.D">{global ? global.btcDominance.toFixed(1) + "%" : "—"}</Stat>
        <Stat label="ETH.D">{global ? global.ethDominance.toFixed(1) + "%" : "—"}</Stat>
        <Stat label="F&G">
          <span className={fgColor}>
            {fearGreed ? `${fearGreed.value} ${fearGreed.classification}` : "—"}
          </span>
        </Stat>

        <div className="ml-auto flex items-center gap-4">
          <Stat label="ONCHAIN">
            <span className={premium?.onChain ? "text-term-green" : "text-term-dim"}>
              {premium?.onChain ? "ON" : "—"}
            </span>
          </Stat>
          <Stat label="SOCIAL">
            <span className={premium?.social ? "text-term-green" : "text-term-dim"}>
              {premium?.social ? "ON" : "—"}
            </span>
          </Stat>
          <Stat label="RFRSH">{countdown}s</Stat>
          <span className="text-xs text-term-cyan font-semibold tabular-nums">
            {clock}
          </span>
        </div>
      </div>
    </div>
  );
}
