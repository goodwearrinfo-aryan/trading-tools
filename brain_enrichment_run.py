#!/usr/bin/env python3
"""Brain enrichment pipeline — 100-finder scale (NVIDIA API + colibri fallback).

Discovers 100 Polymarket edges via parallel queries (NVIDIA → colibri → simulated) + multi-lens voting + vault sync.
"""

import json
import subprocess
import sys
import os
import requests
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

PIPELINE_DIR = Path(__file__).parent
CONFIG_FILE = PIPELINE_DIR / "brain_enrichment_config.json"
STATE_FILE = PIPELINE_DIR / "brain_enrichment_state.json"
VAULT_DIR = Path.home() / "Documents" / "PolymarketVault" / "Brain" / "Findings"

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
    try:
        nvidia_key = os.environ.get("NVIDIA_API_KEY")

        if not nvidia_key:
            return query_colibri_for_findings(domain, index)

        # Real NVIDIA API call
        url = "https://integrate.api.nvidia.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {nvidia_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": "meta/llama-4-maverick-17b-128e-instruct",
            "messages": [{
                "role": "user",
                "content": f"""Find novel Polymarket edges in: {domain}

Return JSON: {{title: string, signal: string, confidence: 0-1}}
Only return 1 signal. Valid JSON only."""
            }],
            "max_tokens": 300,
            "temperature": 0.7
        }

        response = requests.post(url, headers=headers, json=payload, timeout=10)

        if response.status_code == 200:
            result = response.json()
            content = result["choices"][0]["message"]["content"]
            try:
                finding = json.loads(content)
                finding["source"] = "NVIDIA API"
                finding["finder"] = domain
                return finding
            except json.JSONDecodeError:
                return query_colibri_for_findings(domain, index)
        else:
            return query_colibri_for_findings(domain, index)

    except Exception as e:
        print(f"  [warn] {domain}: {str(e)[:60]}")
        return query_colibri_for_findings(domain, index)

def check_backend_available():
    """Return (ok, description) for the inference backend.

    A run with no reachable backend is a failure, not an occasion to invent
    findings. Callers must abort when this returns False.
    """
    if os.environ.get("NVIDIA_API_KEY"):
        return True, "NVIDIA API (meta/llama-4-maverick-17b-128e-instruct)"

    if os.environ.get("COLI_MODEL"):
        model_dir = Path(os.environ["COLI_MODEL"]).expanduser()
        if model_dir.is_dir() and any(model_dir.glob("out-*.safetensors")):
            return True, f"colibri local ({model_dir})"

    return False, "none"

def run_pipeline():
    """Execute 100-finder pipeline with parallel discovery."""
    print(f"[{datetime.now().isoformat()}] Starting 100-finder brain enrichment pipeline...")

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
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {
            executor.submit(query_nvidia_for_findings, domain, idx): domain
            for idx, domain in enumerate(FINDER_DOMAINS)
        }

        completed = 0
        for future in as_completed(futures):
            finding = future.result()
            if finding:
                findings.append(finding)
            completed += 1
            if completed % 10 == 0:
                print(f"  {completed}/100 discoveries completed")

    queried = len(FINDER_DOMAINS)
    print(f"  Answered: {len(findings)}/{queried} domains "
          f"({queried - len(findings)} returned nothing)")

    if not findings:
        print("  ABORT: backend reachable but returned zero findings. "
              "Nothing written to the vault.")
        return False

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
