"use client";

import type { Coin } from "./types";
import { fmtUsd, fmtPct, pctClass } from "./format";

function Row({ c, onSelect }: { c: Coin; onSelect: (c: Coin) => void }) {
  return (
    <button
      onClick={() => onSelect(c)}
      className="w-full flex items-center justify-between px-2 py-1 hover:bg-term-panel2 text-xs"
    >
      <span className="flex items-center gap-1.5 min-w-0">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={c.image} alt="" width={14} height={14} className="rounded-full" />
        <span className="font-semibold">{c.symbol}</span>
      </span>
      <span className="flex items-center gap-2 tabular-nums">
        <span className="text-term-dim">{fmtUsd(c.price)}</span>
        <span className={`${pctClass(c.change24h)} w-16 text-right`}>{fmtPct(c.change24h)}</span>
      </span>
    </button>
  );
}

export default function Movers({
  gainers,
  losers,
  onSelect,
}: {
  gainers: Coin[];
  losers: Coin[];
  onSelect: (c: Coin) => void;
}) {
  return (
    <div className="grid grid-cols-2 gap-px bg-term-border h-full">
      <div className="bg-term-panel flex flex-col">
        <div className="px-2 py-1 text-[10px] uppercase tracking-wider text-term-green border-b border-term-border">
          ▲ Gainers 24h
        </div>
        <div className="flex-1 overflow-auto">
          {gainers.map((c) => (
            <Row key={c.id} c={c} onSelect={onSelect} />
          ))}
        </div>
      </div>
      <div className="bg-term-panel flex flex-col">
        <div className="px-2 py-1 text-[10px] uppercase tracking-wider text-term-red border-b border-term-border">
          ▼ Losers 24h
        </div>
        <div className="flex-1 overflow-auto">
          {losers.map((c) => (
            <Row key={c.id} c={c} onSelect={onSelect} />
          ))}
        </div>
      </div>
    </div>
  );
}
