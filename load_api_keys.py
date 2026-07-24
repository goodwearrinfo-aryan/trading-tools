#!/usr/bin/env python3
"""Load API keys from CSV into environment."""

import csv
import os
from pathlib import Path

CSV_FILE = Path.home() / "Desktop" / "api_keys.csv"

def load_keys():
    """Load keys from CSV and export as env vars."""
    if not CSV_FILE.exists():
        print(f"❌ API keys CSV not found at {CSV_FILE}")
        return False

    with open(CSV_FILE) as f:
        reader = csv.DictReader(f)
        for row in reader:
            provider = row["provider"].upper()
            api_key = row["api_key"]
            env_var = f"{provider}_API_KEY"
            os.environ[env_var] = api_key
            print(f"✅ {env_var} loaded")

    return True

if __name__ == "__main__":
    load_keys()
