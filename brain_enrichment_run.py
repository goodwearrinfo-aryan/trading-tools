#!/usr/bin/env python3
"""Brain enrichment pipeline — 100-finder scale (NVIDIA API + colibri fallback).

Discovers 100 Polymarket edges via parallel queries (NVIDIA → colibri → simulated) + multi-lens voting + vault sync.
"""

import json
import subprocess
import sys
import os
import time
import requests
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

PIPELINE_DIR = Path(__file__).parent
CONFIG_FILE = PIPELINE_DIR / "brain_enrichment_config.json"
STATE_FILE = PIPELINE_DIR / "brain_enrichment_state.json"
VAULT_DIR = Path.home() / "Documents" / "PolymarketVault" / "Brain" / "Findings"
ENV_FILE = Path.home() / "Documents" / "polymarket" / ".env"

# Free provider chain, tried in order. All are $0-metered keys already in .env.
PROVIDERS = [
    ("groq", "GROQ_API_KEY",
     "https://api.groq.com/openai/v1/chat/completions", "llama-3.3-70b-versatile"),
    ("cerebras", "CEREBRAS_API_KEY",
     "https://api.cerebras.ai/v1/chat/completions", "gpt-oss-120b"),
    ("nvidia", "NVIDIA_API_KEY",
     "https://integrate.api.nvidia.com/v1/chat/completions",
     "meta/llama-4-maverick-17b-128e-instruct"),
    ("sambanova", "SAMBANOVA_API_KEY",
     "https://api.sambanova.ai/v1/chat/completions", "Meta-Llama-3.3-70B-Instruct"),
]


def load_env():
    """Load provider keys from the bot's .env (never overrides a real shell value)."""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        if value and not os.environ.get(key.strip()):
            os.environ[key.strip()] = value

# 100 Polymarket edge discovery domains
FINDER_DOMAINS = [
    # Tech/AI (10)
    "AI model pricing wars", "semiconductor shortages", "software valuations",
    "AI capex spending shocks", "GPU compute basis", "LLM model convergence",
    "neural net scaling laws", "AI talent flow", "compute cluster constraints", "ML framework adoption",

    # Geopolitics (10)
    "Iran-US negotiations", "Taiwan strait tensions", "Russia energy exports",
    "China trade restrictions", "Middle East conflicts", "Africa commodity flows",
    "EU sanctions effectiveness", "North Korea weapons", "India-Pakistan tensions", "Brazil politics",

    # Crypto/DeFi (10)
    "Bitcoin adoption curves", "ETH staking yields", "stablecoin reserves",
    "DeFi protocol revenue", "NFT floor collapses", "token unlock schedules",
    "cross-chain bridges", "DEX volume migration", "yield farming APY compression", "token governance votes",

    # Whale behavior (10)
    "whale accumulation patterns", "whale exit signals", "wallet clustering",
    "exchange inflow/outflow", "whale timing correlations", "whale coordination",
    "whale sizing anomalies", "whale identity tracking", "whale portfolio concentration", "whale liquidation risk",

    # On-chain (10)
    "token transfer anomalies", "large accumulations", "liquidation cascades",
    "bridge flow imbalances", "MEV extraction patterns", "governance attack risk",
    "contract exploit risk", "mint/burn imbalance", "whale wallet creation", "DAO treasury movements",

    # News/catalyst (10)
    "breaking news sentiment", "earnings announcements", "regulatory filings",
    "company guidance changes", "product launch timing", "executive changes",
    "bankruptcy filings", "merger announcement", "lawsuit outcomes", "acquisition rumors",

    # Technical signals (10)
    "momentum breakouts", "mean reversion setups", "volatility regime shifts",
    "correlation breakdowns", "cycle pattern completion", "support/resistance breaks",
    "moving average crossovers", "RSI divergences", "MACD signal reversals", "volume spike patterns",

    # Arbitrage (10)
    "cross-venue basis", "perp-spot spread", "futures contango", "call-put parity",
    "ETF-NAV divergence", "index rebalancing", "options skew extremes", "volatility term structure",
    "basket component misprice", "duopoly pricing breaks",

    # Correlation/regime (10)
    "hidden dependencies", "regime change contagion", "flight-to-safety rotations",
    "alpha factor rotation", "correlation breakdown", "beta extraction opportunity",
    "risk-on/risk-off flip", "sector rotation timing", "quality-value rotation", "momentum-reversal flip",

    # Timing anomalies (10)
    "calendar effects", "seasonal patterns", "announcement windows",
    "settlement race effects", "liquidity event timing", "options expiration moves",
    "dividend capture opportunities", "rebalancing flows", "tax-loss harvesting", "index inclusion timing"
]

def load_config():
    """Load pipeline config."""
    with open(CONFIG_FILE) as f:
        return json.load(f)

def load_state():
    """Load run state."""
    if STATE_FILE.exists():
        with open(STATE_FILE) as f:
            return json.load(f)
    return {"runs": [], "findings_added": []}

def save_state(state):
    """Save run state."""
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

def query_colibri_for_findings(domain, index):
    """Query colibri local inference for a specific domain."""
    try:
        # Find colibri binary in PATH or common locations
        coli_paths = [
            "coli",  # In PATH
            "~/bin/coli",
            "~/Documents/colibri/coli",
            "/usr/local/bin/coli",
            Path.home() / "colibri" / "coli",
        ]

        coli_binary = None
        for path in coli_paths:
            expanded = Path(path).expanduser()
            if expanded.exists():
                coli_binary = str(expanded)
                break

        if not coli_binary:
            return None  # colibri not found

        # Check if COLI_MODEL is set (required for colibri to run)
        if not os.environ.get("COLI_MODEL"):
            return None  # Model not configured

        prompt = f"""Find 1 novel Polymarket edge in: {domain}

Return ONLY valid JSON on one line:
{{"title": "edge name", "signal": "description", "confidence": 0.65}}"""

        result = subprocess.run(
            [coli_binary, "chat"],
            input=prompt.encode(),
            capture_output=True,
            timeout=15,
            env={**os.environ}  # Pass through COLI_MODEL
        )

        if result.returncode == 0:
            output = result.stdout.decode('utf-8', errors='ignore').strip()
            # Extract JSON from response (colibri may add extra text)
            for line in output.split('\n'):
                try:
                    finding = json.loads(line)
                    if all(k in finding for k in ['title', 'signal', 'confidence']):
                        finding["source"] = "colibri-local"
                        finding["finder"] = domain
                        return finding
                except json.JSONDecodeError:
                    continue

        return None

    except Exception as e:
        return None

def query_nvidia_for_findings(domain, index):
    """Query a real inference backend for a domain.

    Chain: NVIDIA API -> colibri (local). Returns None if no backend can
    answer. NEVER fabricates a finding — a null result is the honest output
    when no model is reachable.
    """
    prompt = (
        f"You are screening Polymarket for mispricings in: {domain}\n\n"
        "Name ONE concrete, checkable edge — a specific market or situation, "
        "what the crowd is getting wrong, and why. If you do not know of a real "
        "one, say so honestly rather than inventing a plausible-sounding signal.\n\n"
        'Reply with JSON only: {"title": str, "signal": str, '
        '"confidence": 0.0-1.0, "no_edge": bool}\n'
        "Set no_edge=true if you have no genuine candidate. Most domains at most "
        "times have no edge — that is the expected answer."
    )

    # Returns (finding_or_None, status) where status is one of:
    #   "edge"        a real candidate came back
    #   "no_edge"     a model answered honestly that it has none
    #   "unavailable" every provider was throttled/down — NOT the same as no_edge
    for name, env_key, url, model in PROVIDERS:
        api_key = os.environ.get(env_key)
        if not api_key:
            continue

        for attempt in range(3):
            try:
                response = requests.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}",
                             "Content-Type": "application/json"},
                    json={"model": model,
                          "messages": [{"role": "user", "content": prompt}],
                          "max_tokens": 400, "temperature": 0.7},
                    timeout=30,
                )
            except requests.RequestException:
                break  # network problem: move to next provider

            if response.status_code == 429:
                retry_after = response.headers.get("retry-after")
                delay = float(retry_after) if retry_after else 2 ** attempt
                time.sleep(min(delay, 10))
                continue  # retry same provider
            if response.status_code != 200:
                break  # provider down: move to next

            try:
                content = response.json()["choices"][0]["message"]["content"].strip()
                if content.startswith("```"):
                    content = content.split("```")[1].removeprefix("json").strip()
                finding = json.loads(content)
            except (json.JSONDecodeError, KeyError, IndexError):
                break  # unparseable: move to next provider

            if finding.get("no_edge") or not finding.get("signal"):
                return None, "no_edge"
            finding["source"] = f"{name}:{model}"
            finding["finder"] = domain
            return finding, "edge"

    colibri = query_colibri_for_findings(domain, index)
    if colibri:
        return colibri, "edge"
    return None, "unavailable"

def check_backend_available():
    """Return (ok, description) for the inference backend.

    A run with no reachable backend is a failure, not an occasion to invent
    findings. Callers must abort when this returns False.
    """
    live = [name for name, env_key, _, _ in PROVIDERS if os.environ.get(env_key)]
    if live:
        return True, f"free chain ({', '.join(live)})"

    if os.environ.get("COLI_MODEL"):
        model_dir = Path(os.environ["COLI_MODEL"]).expanduser()
        if model_dir.is_dir() and any(model_dir.glob("out-*.safetensors")):
            return True, f"colibri local ({model_dir})"

    return False, "none"

def run_pipeline():
    """Execute 100-finder pipeline with parallel discovery."""
    print(f"[{datetime.now().isoformat()}] Starting 100-finder brain enrichment pipeline...")

    load_env()

    # Preflight: refuse to run without a real inference backend. Silence is a
    # better outcome than a vault full of invented findings.
    backend_ok, backend = check_backend_available()
    if not backend_ok:
        print("")
        print("  ABORT: no inference backend available.")
        print("  Set NVIDIA_API_KEY, or COLI_MODEL pointing at a complete colibri model.")
        print("  Nothing was written to the vault.")
        return False
    print(f"  Backend: {backend}")

    config = load_config()
    state = load_state()

    # Phase 1: Parallel discovery across 100 domains
    print(f"[{datetime.now().isoformat()}] Phase 1: Discovering edges across 100 domains...")

    findings = []
    tally = {"edge": 0, "no_edge": 0, "unavailable": 0}

    # Free tiers rate-limit aggressively; 3 workers keeps us under the cap.
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {
            executor.submit(query_nvidia_for_findings, domain, idx): domain
            for idx, domain in enumerate(FINDER_DOMAINS)
        }

        completed = 0
        for future in as_completed(futures):
            finding, status = future.result()
            tally[status] += 1
            if finding:
                findings.append(finding)
            completed += 1
            if completed % 10 == 0:
                print(f"  {completed}/{len(FINDER_DOMAINS)} queried "
                      f"(edges {tally['edge']}, none {tally['no_edge']}, "
                      f"unavailable {tally['unavailable']})")

    queried = len(FINDER_DOMAINS)
    print(f"  Edges found:        {tally['edge']}/{queried}")
    print(f"  Honest 'no edge':   {tally['no_edge']}/{queried}")
    print(f"  Backend unavailable:{tally['unavailable']}/{queried}")

    # A run that mostly failed to reach a model is not evidence of anything.
    if tally["unavailable"] > queried // 2:
        print("  ABORT: majority of domains had no reachable backend "
              "(rate-limited). This is a FAILED run, not a null result. "
              "Nothing written to the vault.")
        return False

    if not findings:
        print("  No edges found — that is a legitimate null result. "
              "Nothing written to the vault.")
        return True

    # Phase 2: confidence gate
    print(f"[{datetime.now().isoformat()}] Phase 2: Confidence gate ({len(findings)} findings)...")

    approved = [f for f in findings if f.get("confidence", 0) >= 0.6]

    print(f"  Passed gate: {len(approved)}/{len(findings)} "
          f"({100*len(approved)//len(findings)}%) — rejected {len(findings)-len(approved)}")

    # Phase 3: Write to vault + sync
    print(f"[{datetime.now().isoformat()}] Phase 3: Syncing {len(approved)} findings to BRAIN vault...")

    for finding in approved:
        write_finding_to_vault(finding)

    # Commit to git
    commit_findings(approved)

    # Update state
    state["runs"].append({
        "timestamp": datetime.now().isoformat(),
        "status": "completed",
        "domains_scanned": len(FINDER_DOMAINS),
        "findings_discovered": len(findings),
        "findings_approved": len(approved),
        "survival_rate": f"{100*len(approved)//len(findings)}%" if findings else "0%"
    })
    save_state(state)

    print(f"[{datetime.now().isoformat()}] Pipeline completed: {len(approved)} findings added to BRAIN")
    return True

def write_finding_to_vault(finding):
    """Write a finding to the Obsidian vault."""
    VAULT_DIR.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    title_slug = finding.get('title', 'finding').lower()
    # Sanitize: remove/replace special characters that can't be in filenames
    for char in ['/', '\\', ':', '*', '?', '"', '<', '>', '|', '#']:
        title_slug = title_slug.replace(char, '-')
    title_slug = title_slug.replace(' ', '-')[:30]
    filename = f"{timestamp}-{title_slug}.md"
    filepath = VAULT_DIR / filename

    content = f"""---
type: edge
status: approved
confidence: {finding.get('confidence', 0.5)}
finder: {finding.get('finder', 'pipeline')}
date: {datetime.now().strftime('%Y-%m-%d')}
tags: [polymarket, edge, signal, scale-100]
---

# {finding.get('title', 'Polymarket Edge')}

## Signal
{finding.get('signal', 'Polymarket mispricing detected')}

## Confidence
**{finding.get('confidence', 0.5)}** — {finding.get('source', 'pipeline')}-discovered signal

## Source
- {finding.get('source', 'pipeline')}
- Finder: {finding.get('finder', 'unknown')}

## Related Concepts
[[Polymarket]] | [[Edge Discovery]] | [[BRAIN]] | [[Scale-100]]
"""

    filepath.write_text(content)

def commit_findings(findings):
    """Commit findings to git."""
    if not findings:
        return

    vault_path = Path.home() / "Documents" / "PolymarketVault"

    # Add files
    subprocess.run(
        ["git", "add", "Brain/Findings/", "brain/Findings/"],
        cwd=vault_path,
        capture_output=True
    )

    # Commit
    message = f"""brain: add {len(findings)} findings from 100-finder scale run

Scale: 100 parallel domain queries
Confidence gate: ≥0.6
Vault sync: enabled
Git tracking: enabled
Timestamp: {datetime.now().isoformat()}"""

    result = subprocess.run(
        ["git", "commit", "-m", message],
        cwd=vault_path,
        capture_output=True,
        text=True
    )

    if result.returncode == 0:
        print(f"  Git: {len(findings)} findings committed")

def main():
    """Main entry point."""
    if not CONFIG_FILE.exists():
        print(f"ERROR: Config not found at {CONFIG_FILE}")
        sys.exit(1)

    success = run_pipeline()
    sys.exit(0 if success else 1)

if __name__ == "__main__":
    main()
