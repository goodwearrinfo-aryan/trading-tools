# design-sync notes — crypto-terminal-ui

Repo-specific gotchas for future syncs.

## Provenance
- This package was extracted 2026-06-13 from `~/Documents/crypto-bloomberg` (Next.js app): `components/*.tsx` + `lib/format.ts` → `src/`, `@/lib/format` alias rewritten to `./format`. If the app's components change, re-extract by hand — there is no automated link.
- `PriceChart` was decoupled from the app's `/api/ohlc` fetch: it now takes `candles?: Candle[]` or `fetchCandles?: (coinId, interval)` and falls back to deterministic seeded demo candles when neither is given. Previews rely on that demo fallback.

## Build / converter
- Build is `npm run build` = tsc (ESM + .d.ts → dist/) + tailwind CLI (src/styles.css → dist/styles.css). Tailwind v3 with custom `term.*` color tokens in tailwind.config.ts.
- Converter entry: `--entry ./dist/index.js --node-modules ./node_modules`.
- Render check: no playwright chromium cached on this Mac; validate/capture run against system Chrome via `DS_CHROMIUM_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"` (playwright npm pkg installed in .ds-sync, no browser download).

## Fonts
- App used next/font for IBM Plex Mono, so the repo ships no font files. `assets/fonts/` holds IBM Plex Mono woff2 400/500/600/700 (SIL OFL, from @fontsource/ibm-plex-mono@5.1.0) + `ibm-plex-mono.css`, wired via `cfg.extraFonts`. "JetBrains Mono" remains in the CSS stack as an unshipped fallback — IBM Plex Mono ships first, so it never hits; ignore any future [FONT_MISSING] mention of JetBrains Mono.

## Previews (all 6 authored, .design-sync/previews/)
- Coin icons are data-URI SVG circles — never remote coingecko URLs (network-dependent renders).
- Wrap every export in a sized `#0a0c0f` container; page body is black, large black filler below cells in screenshots is normal.
- StatusBar needs ~1200px width → `cfg.overrides.StatusBar.viewport = "1280x200"`. Clock cell renders blank in static capture (1s setInterval) — expected, don't fail it.
- PriceChart: pass only a realistic `coin`; demo candles auto-generate (header price is the last demo close, not coin.price). Wrapper needs explicit height (360px). lightweight-charts draws within the capture window — no delay needed. TradingView logo bottom-left is baked into the lib, not a defect.
- List components (NewsFeed, Movers) clip mid-row at container bottom (overflow-auto) and Movers leaves flex-fill space below short lists — both expected, not defects.
- Hover/flash states (MarketTable price flash-up/flash-down animation) can't render statically — not covered by previews.

## Re-sync risks
- **Upstream drift**: src/ is a manual snapshot of crypto-bloomberg's components; a re-sync after app changes silently syncs stale components unless re-extracted.
- **Demo-data realism**: prices/percents inlined in previews (BTC ~$104k era) will read as dated eventually; cosmetic only.
- **Toolchain**: node v22.22.3, tailwind 3.4.10, typescript 5.5.4, lightweight-charts 4.2.0 pinned in package-lock. tsc output is deterministic; tailwind minify assumed stable across patch versions.
- **Network-fetched assets**: fonts were fetched once from jsDelivr and committed — no network needed on re-sync.
- **Verification**: all 6 components captured + graded good on 2026-06-13; grades live in gitignored .cache (carry-forward comes from the uploaded _ds_sync.json once the first upload lands). Upload was pending claude.ai /login at the time of writing — if `projectId` is missing from design-sync.config.json, the first upload never completed.
