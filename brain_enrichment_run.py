#!/usr/bin/env python3
"""Brain enrichment pipeline launcher — feeds Polymarket edge findings into BRAIN vault."""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PIPELINE_DIR = Path(__file__).parent
CONFIG_FILE = PIPELINE_DIR / "brain_enrichment_config.json"
WORKFLOW_FILE = PIPELINE_DIR / "brain_enrichment_pipeline.js"
STATE_FILE = PIPELINE_DIR / "brain_enrichment_state.json"


def load_config():
    """Load pipeline config."""
    with open(CONFIG_FILE) as f:
        return json.load(f)


def load_state():
    """Load run state (for deduplication, etc)."""
    if STATE_FILE.exists():
        with open(STATE_FILE) as f:
            return json.load(f)
    return {"runs": [], "findings_added": []}


def save_state(state):
    """Save run state."""
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def run_workflow():
    """Execute the brain enrichment workflow via Claude Code."""
    print(f"[{datetime.now().isoformat()}] Starting brain enrichment pipeline...")
    print(f"Workflow: {WORKFLOW_FILE}")
    print(f"Config: {CONFIG_FILE}")

    config = load_config()
    state = load_state()

    # Invoke the workflow via claude CLI
    cmd = [
        "claude",
        "workflow",
        str(WORKFLOW_FILE),
        "--args",
        json.dumps({"config": config, "state": state}),
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if result.returncode != 0:
            print(f"ERROR: Workflow failed with code {result.returncode}")
            print(f"stderr: {result.stderr}")
            return False

        print(f"[{datetime.now().isoformat()}] Workflow completed successfully")
        print(f"stdout: {result.stdout[:500]}")

        # Update state with this run
        state["runs"].append({
            "timestamp": datetime.now().isoformat(),
            "status": "completed",
            "config_version": config.get("pipeline", {}).get("version")
        })
        save_state(state)
        return True

    except subprocess.TimeoutExpired:
        print(f"ERROR: Workflow timeout after 30 minutes")
        return False
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {str(e)}")
        return False


def main():
    """Main entry point."""
    if not CONFIG_FILE.exists():
        print(f"ERROR: Config not found at {CONFIG_FILE}")
        sys.exit(1)

    if not WORKFLOW_FILE.exists():
        print(f"ERROR: Workflow not found at {WORKFLOW_FILE}")
        sys.exit(1)

    success = run_workflow()
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
