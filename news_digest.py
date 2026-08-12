#!/usr/bin/env python3
"""news_digest — keyless global market-news digest for the edge-bots fleet.

Pulls headlines that plausibly move money (macro, rates, equities, crypto,
geopolitics/energy) from FREE, keyless sources and prints one digest per run into
the workflow log + job summary.

Deliberately does NOT score impact or raise alerts. The bots here run structural /
carry strategies (funding, basis, pairs, VRP) that exit on convergence or a timer,
so a headline rarely invalidates one — and an LLM tagging every headline "important"
would just train you to ignore warnings. This reports; judgment stays with the human.

Keyless by construction: no API key, no secret, nothing to rotate or leak.
"""
import json, sys, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone

UA = {"User-Agent": "edge-bots-news/1.0"}
TIMEOUT = 25

# GDELT requires multi-word terms QUOTED. Unquoted phrases return an HTML error page,
# not JSON, so the digest silently showed "no news" for every topic (2026-08-12).
TOPICS = {
    "macro/rates": '("federal reserve" OR inflation OR "interest rates" OR CPI)',
    "equities":    '("stock market" OR earnings OR nasdaq OR "S&P 500")',
    "crypto":      '(bitcoin OR ethereum OR crypto)',
    "geo/energy":  '("oil prices" OR OPEC OR sanctions OR tariffs)',
}
RSS = {
    "Fed press":  "https://www.federalreserve.gov/feeds/press_all.xml",
    "CNBC top":   "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
}


def _get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT).read()


def gdelt(query, n=5, tries=3):
    """GDELT 2.0 doc API — keyless, global, updates every 15 min.

    It rate-limits (429) on back-to-back calls, so space the topics out and back off
    rather than hammering: a 429 storm looks exactly like "no news today"."""
    url = ("https://api.gdeltproject.org/api/v2/doc/doc?query="
           + urllib.parse.quote(query)                     # MUST encode: raw spaces/parens
           + f"&mode=artlist&maxrecords={n}&format=json&timespan=1d&sort=hybridrel")
    for attempt in range(tries):
        try:
            raw = _get(url).decode("utf-8", "replace")
            arts = json.loads(raw).get("articles", [])
            break
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(6 * (attempt + 1))
    return [(a.get("title", "").strip(), a.get("domain", ""), a.get("seendate", "")) for a in arts]


def rss(url, n=4):
    root = ET.fromstring(_get(url))
    out = []
    for item in root.iter("item"):
        t = (item.findtext("title") or "").strip()
        d = (item.findtext("pubDate") or "")[:16]
        if t:
            out.append((t, "", d))
        if len(out) >= n:
            break
    return out


def main():
    lines = [f"# market news — {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", ""]
    failures = []
    for label, q in TOPICS.items():
        lines.append(f"## {label}")
        try:
            items = gdelt(q)
            time.sleep(8)                  # be a good citizen; GDELT 429s on rapid calls
            lines += [f"- {t[:150]}  _{d}_" for t, d, _ in items] or ["- (nothing in the last 24h)"]
        except Exception as e:
            failures.append(f"{label}: {type(e).__name__}")
            lines.append(f"- FEED FAILED ({type(e).__name__})")   # loud, never silent
        lines.append("")
    for label, url in RSS.items():
        lines.append(f"## {label}")
        try:
            lines += [f"- {t[:150]}" for t, _, _ in rss(url)] or ["- (empty)"]
        except Exception as e:
            failures.append(f"{label}: {type(e).__name__}")
            lines.append(f"- FEED FAILED ({type(e).__name__})")
        lines.append("")

    body = "\n".join(lines)
    print(body)
    import os
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write(body + "\n")
    for f in failures:
        print(f"::warning::news source down — {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
