"use client";

import { useEffect, useRef } from "react";
import type { Coin } from "./types";
import Sparkline from "./Sparkline";
import { fmtUsd, fmtCompact, fmtPct, pctClass } from "./format";

function PriceCell({ coin }: { coin: Coin }) {
  const prev = useRef<number>(coin.price);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (coin.price !== prev.current && ref.current) {
      const up = coin.price > prev.current;
      ref.current.classList.remove("flash-up", "flash-down");
      void ref.current.offsetWidth; // reflow to restart animation
      ref.current.classList.add(up ? "flash-up" : "flash-down");
      prev.current = coin.price;
    }
  }, [coin.price]);
  return (
    <span ref={ref} className="tabular-nums">
      {fmtUsd(coin.price)}
    </span>
  );
}

export default function MarketTable({
  coins,
  selected,
  onSelect,
}: {
  coins: Coin[];
  selected: string;
  onSelect: (coin: Coin) => void;
}) {
  return (
    <div className="h-full overflow-auto">
      <table className="w-full text-xs border-collapse">
        <thead className="sticky top-0 bg-term-panel2 z-10">
          <tr className="text-term-dim text-[10px] uppercase tracking-wider border-b border-term-border">
            <th className="text-left font-medium px-2 py-1.5 w-8">#</th>
            <th className="text-left font-medium px-2 py-1.5">Asset</th>
            <th className="text-right font-medium px-2 py-1.5">Price</th>
            <th className="text-right font-medium px-2 py-1.5">1h</th>
            <th className="text-right font-medium px-2 py-1.5">24h</th>
            <th className="text-right font-medium px-2 py-1.5">7d</th>
            <th className="text-right font-medium px-2 py-1.5 hidden md:table-cell">Mkt Cap</th>
            <th className="text-right font-medium px-2 py-1.5 hidden lg:table-cell">Volume</th>
            <th className="text-right font-medium px-2 py-1.5 hidden sm:table-cell">7d Chart</th>
          </tr>
        </thead>
        <tbody>
          {coins.map((c) => {
            const active = c.id === selected;
            return (
              <tr
                key={c.id}
                onClick={() => onSelect(c)}
                className={`cursor-pointer border-b border-term-grid hover:bg-term-panel2 ${
                  active ? "bg-term-panel2 ring-1 ring-term-amber/40" : ""
                }`}
              >
                <td className="px-2 py-1 text-term-dim tabular-nums">{c.rank ?? "—"}</td>
                <td className="px-2 py-1">
                  <div className="flex items-center gap-2">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={c.image} alt="" width={16} height={16} className="rounded-full" />
                    <span className="font-semibold text-term-text">{c.symbol}</span>
                    <span className="text-term-dim hidden md:inline truncate max-w-[120px]">
                      {c.name}
                    </span>
                  </div>
                </td>
                <td className="px-2 py-1 text-right font-semibold">
                  <PriceCell coin={c} />
                </td>
                <td className={`px-2 py-1 text-right tabular-nums ${pctClass(c.change1h)}`}>
                  {fmtPct(c.change1h)}
                </td>
                <td className={`px-2 py-1 text-right tabular-nums ${pctClass(c.change24h)}`}>
                  {fmtPct(c.change24h)}
                </td>
                <td className={`px-2 py-1 text-right tabular-nums ${pctClass(c.change7d)}`}>
                  {fmtPct(c.change7d)}
                </td>
                <td className="px-2 py-1 text-right tabular-nums text-term-text hidden md:table-cell">
                  ${fmtCompact(c.marketCap)}
                </td>
                <td className="px-2 py-1 text-right tabular-nums text-term-dim hidden lg:table-cell">
                  ${fmtCompact(c.volume24h)}
                </td>
                <td className="px-2 py-1 hidden sm:table-cell">
                  <div className="flex justify-end">
                    <Sparkline data={c.sparkline} />
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
