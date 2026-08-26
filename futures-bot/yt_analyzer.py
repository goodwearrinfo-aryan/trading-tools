#!/usr/bin/env python3
"""
YouTube Trading Analyzer → Obsidian
====================================
Takes a YouTube URL, fetches the transcript, analyzes it through the lens
of your Polymarket bot BRAIN (BRAIN.md + leg registry) using Claude, and
writes a structured note into your Obsidian vault.

Usage:
    python3 yt_analyzer.py <youtube_url>
    python3 yt_analyzer.py <youtube_url> --vault ~/Documents/"Obsidian Vault"
    python3 yt_analyzer.py --batch urls.txt   # analyze a list of URLs

Output: ~/Documents/Obsidian Vault/Polymarket/YT Analysis/<date>-<title>.md
"""

import argparse
import os
import re
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

import anthropic
from youtube_transcript_api import YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound


# ── .env loader (stdlib, zero-dep) ──────────────────────────────────────────────
# yt_analyzer is run manually and via launchd — neither sources the shell profile,
# so read the .env sitting next to this script and seed os.environ (don't clobber
# vars already set in the real environment).
def _load_env():
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

# ── paths ──────────────────────────────────────────────────────────────────────
VAULT       = Path.home() / "Documents" / "Obsidian Vault"
BRAIN_PATH  = Path.home() / "Documents" / "polymarket" / "BRAIN.md"
OUT_DIR     = VAULT / "Polymarket" / "YT Analysis"
LEGS_DIR    = VAULT / "Polymarket" / "Legs"
API_KEY_ENV = "ANTHROPIC_API_KEY"
MODEL       = "claude-sonnet-4-6"

# ── known legs (from BRAIN registry) ──────────────────────────────────────────
KNOWN_LEGS = [
    "nearres", "psconfirm", "sportres", "nearresfade", "quietfade", "panel",
    "alicenews", "newslag", "ytbuzz", "wikivol", "redditbuzz",
    "noevent", "newsno", "nohappen", "weatherno", "btc15no",
    "ladderarb", "longshortbias", "polyflup", "bookpress", "kellyfav",
    "gtrend", "vlrtop", "wcmatch", "famsum", "thetadk", "certsnipe",
    "dipladder", "clusterarb", "socspread", "peacefwd", "fogbuy",
    "crashbuy", "polvol", "latefade", "candlesig",
    # graveyard (for "don't revisit" checks)
    "truefade", "deepfade", "nsfade", "wangfade", "coinup", "coindown",
    "momentum", "walletcopy", "whale", "multiwhale", "buyflow", "sellflow",
    "newmarket", "midfade", "favyes",
]

GRAVEYARD = {
    "truefade", "deepfade", "nsfade", "wangfade", "coinup", "coindown",
    "walletcopy", "whale", "multiwhale", "buyflow", "sellflow",
    "newmarket", "midfade", "favyes",
}


# ── YouTube helpers ────────────────────────────────────────────────────────────
def extract_video_id(url: str) -> str:
    patterns = [
        r"(?:v=|youtu\.be/|embed/)([A-Za-z0-9_-]{11})",
        r"^([A-Za-z0-9_-]{11})$",
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    raise ValueError(f"Cannot extract video ID from: {url}")


def get_transcript(video_id: str) -> tuple[str, str]:
    """Returns (transcript_text, language)."""
    try:
        ytt = YouTubeTranscriptApi()
        transcript_list = ytt.list(video_id)
        # prefer English (manual), then auto-generated English, then anything
        t = None
        for finder in (
            lambda: transcript_list.find_transcript(["en", "en-US", "en-GB"]),
            lambda: transcript_list.find_generated_transcript(["en"]),
            lambda: next(iter(transcript_list)),
        ):
            try:
                t = finder()
                break
            except Exception:
                continue
        if t is None:
            raise RuntimeError("no transcripts in any language")
        entries = t.fetch()
        text = " ".join(e.text for e in entries).strip()
        if len(text) < 50:
            raise RuntimeError(f"transcript too short ({len(text)} chars) — likely music/empty")
        return text, t.language
    except (TranscriptsDisabled, NoTranscriptFound) as e:
        raise RuntimeError(f"No transcript available: {e}")


def get_video_metadata(video_id: str) -> dict:
    """Fetch title + channel via yt-dlp (no API key needed)."""
    try:
        import subprocess
        result = subprocess.run(
            ["yt-dlp", "--dump-json", "--no-playlist",
             f"https://www.youtube.com/watch?v={video_id}"],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode == 0:
            import json
            data = json.loads(result.stdout)
            return {
                "title":    data.get("title", video_id),
                "channel":  data.get("uploader", "unknown"),
                "duration": data.get("duration_string", "?"),
                "upload":   data.get("upload_date", "")[:10],
                "url":      f"https://www.youtube.com/watch?v={video_id}",
            }
    except Exception:
        pass
    return {
        "title":   video_id,
        "channel": "unknown",
        "duration": "?",
        "upload":  "",
        "url":     f"https://www.youtube.com/watch?v={video_id}",
    }


# ── brain context ──────────────────────────────────────────────────────────────
def load_brain() -> str:
    if BRAIN_PATH.exists():
        return BRAIN_PATH.read_text()
    return "(BRAIN.md not found — using embedded knowledge only)"


def load_leg_notes() -> str:
    """Load short summaries from Obsidian leg files."""
    notes = []
    if LEGS_DIR.exists():
        for f in sorted(LEGS_DIR.glob("*.md"))[:15]:  # top 15 legs
            content = f.read_text()[:400]
            notes.append(f"### {f.stem}\n{content}\n")
    return "\n".join(notes)


# ── Claude analysis ────────────────────────────────────────────────────────────
SYSTEM_PROMPT = textwrap.dedent("""
You are a trading research analyst assistant for a Polymarket paper-trading bot.
Your job is to analyze YouTube video transcripts through the specific lens of this
trader's existing knowledge base and return structured Obsidian-ready markdown.

You know this trader's exact system:
- GOAL: Find ONE proven, statistically significant edge on Polymarket (prediction markets)
- Hard rules: paper only, ≥30 exits + CI>0 + DSR + controls negative before claiming edge
- Lead edge: nearres (esports favorites <4h, side-mid [0.88,0.95]) — DSR PASSED
- Key concepts: Wang transform, DSR, bootstrap CI, FLB (favorites underpriced), ATR sizing
- They also run a crypto futures bot watching all Binance USDT perps (EMA crossover + RSI + MACD)
- Graveyard legs (never resurrect): truefade, coinup, coindown, whale-follow family

When analyzing, think about:
1. Does this video introduce a NEW signal or edge hypothesis testable on Polymarket?
2. Does it validate or invalidate any existing leg?
3. Does it suggest improvements to nearres (entry timing, band, stop)?
4. Does it contain crypto signals relevant to the futures bot?
5. Does anything contradict the hard rules or paid-for lessons?

Be skeptical. Flag hype vs. evidence. Note sample sizes and whether backtests are OOS.
""").strip()


OLLAMA_URL   = "http://localhost:11434"
OLLAMA_MODEL = "qwen2.5:7b"   # open-source, fits 16GB RAM


def ollama_available() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=3) as r:
            import json as _json
            models = [m["name"] for m in _json.load(r).get("models", [])]
            return any(OLLAMA_MODEL.split(":")[0] in m for m in models)
    except Exception:
        return False


def analyze_via_ollama(system: str, user_msg: str) -> str:
    """Open-source local LLM — no key, no login, fully offline."""
    import urllib.request, json as _json
    payload = _json.dumps({
        "model": OLLAMA_MODEL,
        "system": system,
        "prompt": user_msg,
        "stream": False,
        "options": {"num_ctx": 16384, "temperature": 0.3},
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate", data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=600) as r:
        return _json.load(r)["response"].strip()


PREFILTER_PROMPT = textwrap.dedent("""
You are a relevance filter for a trading researcher. He researches:
(1) Polymarket prediction-market edges (esports favorites, fades, market microstructure)
(2) Crypto futures trading (candlestick/EMA/RSI strategies on Binance perps)

Given a video transcript, output ONLY a single integer 0-10:
0-2  = unrelated (music, vlogs, entertainment, generic motivation)
3-4  = trading-adjacent but no actionable content (lifestyle, "mindset", broad news)
5-7  = relevant strategy/analysis content worth a deep read
8-10 = directly actionable: specific signals, backtests, prediction-market or perp strategies

Output the integer only. Nothing else.
""").strip()


def quick_score(transcript: str, title: str) -> int | None:
    """Cheap relevance score via local Ollama. None if unavailable/unparseable."""
    try:
        msg = f"Title: {title}\n\nTranscript (excerpt):\n{transcript[:8000]}"
        out = analyze_via_ollama(PREFILTER_PROMPT, msg)
        m = re.search(r"\b(10|[0-9])\b", out)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def claude_cli_available() -> bool:
    import shutil, subprocess
    if not shutil.which("claude"):
        return False
    try:
        r = subprocess.run(["claude", "-p", "Reply with exactly: OK"],
                           capture_output=True, text=True, timeout=60)
        return r.returncode == 0 and "OK" in r.stdout
    except Exception:
        return False


def analyze_via_cli(system: str, user_msg: str) -> str:
    """Use the locally-installed `claude` CLI (no API key needed)."""
    import subprocess
    full_prompt = f"{system}\n\n{user_msg}"
    r = subprocess.run(
        ["claude", "-p", full_prompt, "--model", MODEL],
        capture_output=True, text=True, timeout=300,
    )
    if r.returncode != 0:
        raise RuntimeError(f"claude CLI failed: {r.stderr[:300]}")
    return r.stdout.strip()


def analyze(transcript: str, metadata: dict, brain: str) -> str:
    api_key    = os.environ.get(API_KEY_ENV)
    use_cli    = not api_key and claude_cli_available()
    use_ollama = not api_key and not use_cli and ollama_available()
    if not api_key and not use_cli and not use_ollama:
        return (f"> ⚠️ No analysis backend available. Enable ONE of:\n"
                f"> 1. `claude` CLI: run `claude` in Terminal, then `/login`\n"
                f"> 2. Ollama (open source, offline): install from ollama.com, then `ollama pull {OLLAMA_MODEL}`\n"
                f"> 3. `{API_KEY_ENV}` env var from console.anthropic.com\n\n"
                f"**Transcript excerpt:**\n\n{transcript[:2000]}…")

    client = anthropic.Anthropic(api_key=api_key) if api_key else None

    # trim transcript to fit context (keep first + last portions)
    max_chars = 60_000
    if len(transcript) > max_chars:
        half = max_chars // 2
        transcript = transcript[:half] + "\n\n[… middle trimmed …]\n\n" + transcript[-half:]

    user_msg = f"""
Video: {metadata['title']}
Channel: {metadata['channel']}
Duration: {metadata['duration']}
URL: {metadata['url']}

--- BRAIN.md (my trading system) ---
{brain[:8000]}

--- TRANSCRIPT ---
{transcript}

---

Analyze this transcript and return ONLY the following markdown sections (no preamble):

## Summary
2-3 sentences on what the video is actually about.

## Relevance Score
Rate 1–10 for each:
- Polymarket / prediction market relevance: X/10
- Crypto futures relevance: X/10
- nearres improvement potential: X/10

## Key Insights
Bullet list of the most important facts, claims, or strategies mentioned.
Mark each with [EVIDENCE] if backed by data/study, [CLAIM] if opinion/anecdote.

## Edge Hypotheses
New leg ideas or signal improvements suggested by this video. For each:
- Hypothesis: what to test
- Market type: Polymarket / futures / both
- Related existing leg: (or "new")
- Testable threshold: what would confirm/kill it
- Priority: HIGH / MEDIUM / LOW

## Validates / Contradicts
Does anything in this video support or challenge existing legs?
Reference specific legs by name.

## Graveyard Check
Does the video suggest revisiting any graveyard leg? If yes, explain why the new evidence
would be different from what killed it. If no new evidence, say "skip — no new evidence."

## Action Items
Specific next steps for the bot or research. Be concrete (e.g. "log spread_at_entry on nearres" not "analyze spreads").

## Red Flags
Hype, survivorship bias, missing OOS validation, or anything that would violate hard rules.

## Obsidian Tags
#yt-analysis #<relevant-legs> #<topic>
"""

    if use_cli:
        return analyze_via_cli(SYSTEM_PROMPT, user_msg)
    if use_ollama:
        print(f"  using Ollama {OLLAMA_MODEL} (local, open source) …")
        return analyze_via_ollama(SYSTEM_PROMPT, user_msg)

    last_err = None
    for attempt in range(3):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_msg}],
            )
            return response.content[0].text
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            last_err = e
            wait = 5 * (attempt + 1)
            print(f"  API error (attempt {attempt+1}/3), retrying in {wait}s: {e}")
            import time as _time
            _time.sleep(wait)
    raise RuntimeError(f"Claude API failed after 3 attempts: {last_err}")


# ── obsidian note writer ───────────────────────────────────────────────────────
def write_obsidian_note(metadata: dict, analysis: str, transcript_len: int) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # sanitize title for filename; include video id so distinct videos never collide
    safe_title = re.sub(r'[^\w\s-]', '', metadata['title'])[:60].strip()
    safe_title = re.sub(r'\s+', '-', safe_title) or "untitled"
    date_str   = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    vid        = metadata.get("video_id", "")
    filename   = f"{date_str}-{safe_title}-{vid}.md" if vid else f"{date_str}-{safe_title}.md"
    out_path   = OUT_DIR / filename

    frontmatter = textwrap.dedent(f"""\
        ---
        title: "{metadata['title'].replace('"', "'")}"
        channel: "{metadata['channel']}"
        url: "{metadata['url']}"
        duration: "{metadata['duration']}"
        upload_date: "{metadata['upload']}"
        analyzed: "{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}"
        transcript_chars: {transcript_len}
        type: yt-analysis
        tags: [yt-analysis, trading, polymarket]
        ---

        # {metadata['title']}

        > 🎥 [{metadata['channel']}]({metadata['url']})  ·  {metadata['duration']}  ·  uploaded {metadata['upload']}
        > 📝 Transcript: {transcript_len:,} chars  ·  Analyzed by Claude {MODEL}

    """)

    note = frontmatter + analysis

    # add backlinks to relevant Obsidian leg notes (word-boundary match to avoid
    # e.g. "nearres" matching inside "nearresfade")
    lower = analysis.lower()
    legs_mentioned = [
        l for l in KNOWN_LEGS
        if l not in GRAVEYARD and re.search(rf"\b{re.escape(l.lower())}\b", lower)
    ]
    if legs_mentioned:
        note += "\n\n## Related Leg Notes\n"
        for leg in legs_mentioned[:8]:
            note += f"- [[{leg}]]\n"

    out_path.write_text(note)
    return out_path


# ── main ───────────────────────────────────────────────────────────────────────
def write_skip_note(meta: dict, score: int, transcript_len: int) -> Path:
    """Low-relevance stub so batch results are still browsable in Obsidian."""
    body = (f"## Pre-filter verdict: SKIPPED\n\n"
            f"Relevance score **{score}/10** from local pre-filter (threshold not met) — "
            f"deep analysis not run. Re-analyze manually if this looks wrong:\n\n"
            f"```bash\npython3 ~/Documents/futures-bot/yt_analyzer.py \"{meta['url']}\"\n```\n")
    return write_obsidian_note(meta, body, transcript_len)


def process_url(url: str, brain: str, prefilter_threshold: int | None = None) -> Path:
    """prefilter_threshold: if set and Ollama is up, score first and skip
    deep analysis below the threshold (two-tier batch mode)."""
    print(f"\n→ {url}")
    video_id = extract_video_id(url.strip())

    print(f"  fetching metadata …")
    meta = get_video_metadata(video_id)
    meta["video_id"] = video_id
    print(f"  title   : {meta['title']}")
    print(f"  channel : {meta['channel']}  ({meta['duration']})")

    print(f"  fetching transcript …")
    transcript, lang = get_transcript(video_id)
    print(f"  transcript: {len(transcript):,} chars [{lang}]")

    if prefilter_threshold is not None:
        score = quick_score(transcript, meta["title"])
        if score is not None:
            print(f"  pre-filter score: {score}/10 (threshold {prefilter_threshold})")
            if score < prefilter_threshold:
                out = write_skip_note(meta, score, len(transcript))
                print(f"  ⏭️  skipped (low relevance) → {out.name}")
                return out
        else:
            print(f"  pre-filter unavailable — falling through to deep analysis")

    print(f"  analyzing …")
    analysis = analyze(transcript, meta, brain)

    out = write_obsidian_note(meta, analysis, len(transcript))
    print(f"  ✅ written → {out}")
    return out


def main():
    parser = argparse.ArgumentParser(description="YouTube → Obsidian trading analyzer")
    parser.add_argument("url",   nargs="?", help="YouTube URL to analyze")
    parser.add_argument("--batch", metavar="FILE", help="text file with one URL per line")
    parser.add_argument("--vault", default=str(VAULT), help="Obsidian vault path")
    parser.add_argument("--threshold", type=int, default=5,
                        help="batch pre-filter relevance threshold 0-10 (default 5)")
    parser.add_argument("--no-prefilter", action="store_true",
                        help="batch: deep-analyze every video, skip Ollama pre-filter")
    args = parser.parse_args()

    vault    = Path(args.vault)
    out_dir  = vault / "Polymarket" / "YT Analysis"
    legs_dir = vault / "Polymarket" / "Legs"
    out_dir.mkdir(parents=True, exist_ok=True)

    # patch module-level paths
    global OUT_DIR, LEGS_DIR
    OUT_DIR  = out_dir
    LEGS_DIR = legs_dir

    brain = load_brain()
    print(f"BRAIN.md loaded ({len(brain):,} chars)")

    if args.batch:
        urls = Path(args.batch).read_text().splitlines()
        urls = [u.strip() for u in urls if u.strip() and not u.startswith("#")]
        seen = set()
        urls = [u for u in urls if not (u in seen or seen.add(u))]
        threshold = None if args.no_prefilter else args.threshold
        if threshold is not None and not ollama_available():
            print("Ollama not running — pre-filter disabled, deep-analyzing everything")
            threshold = None
        print(f"Batch: {len(urls)} URLs"
              + (f"  (pre-filter ≥{threshold}/10 via {OLLAMA_MODEL})" if threshold is not None else ""))
        ok = skipped = failed = 0
        for url in urls:
            try:
                out = process_url(url, brain, prefilter_threshold=threshold)
                if "Pre-filter verdict: SKIPPED" in out.read_text():
                    skipped += 1
                else:
                    ok += 1
            except Exception as e:
                failed += 1
                print(f"  ❌ {url}: {e}")
        print(f"\nBatch done: {ok} analyzed, {skipped} pre-filtered out, {failed} failed")
    elif args.url:
        process_url(args.url, brain)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
