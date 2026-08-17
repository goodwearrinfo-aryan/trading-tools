"use client";

import type { NewsItem } from "./types";

function ago(ts: number): string {
  const s = Math.floor(Date.now() / 1000 - ts);
  if (s < 60) return s + "s";
  if (s < 3600) return Math.floor(s / 60) + "m";
  if (s < 86400) return Math.floor(s / 3600) + "h";
  return Math.floor(s / 86400) + "d";
}

export default function NewsFeed({ news }: { news: NewsItem[] }) {
  return (
    <div className="h-full flex flex-col">
      <div className="px-2 py-1 text-[10px] uppercase tracking-wider text-term-amber border-b border-term-border bg-term-panel2">
        ⚡ Newswire
      </div>
      <div className="flex-1 overflow-auto divide-y divide-term-grid">
        {news.length === 0 && (
          <div className="p-3 text-xs text-term-dim">No headlines.</div>
        )}
        {news.map((n) => (
          <a
            key={n.id}
            href={n.url}
            target="_blank"
            rel="noopener noreferrer"
            className="block px-2 py-1.5 hover:bg-term-panel2 group"
          >
            <div className="flex items-start gap-2">
              <span className="text-[10px] text-term-dim tabular-nums mt-0.5 w-8 shrink-0">
                {ago(n.publishedAt)}
              </span>
              <span className="text-xs text-term-text group-hover:text-term-cyan leading-snug">
                {n.title}
              </span>
            </div>
            <div className="text-[10px] text-term-dim pl-10">{n.source}</div>
          </a>
        ))}
      </div>
    </div>
  );
}
