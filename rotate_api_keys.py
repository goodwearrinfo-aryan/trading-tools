#!/usr/bin/env python3
"""Rotate API keys for load balancing and rate limit distribution."""

import csv
import random
from pathlib import Path
from collections import defaultdict

CSV_FILE = Path.home() / "Desktop" / "api_keys.csv"

def load_all_keys():
    """Load all keys grouped by provider."""
    keys_by_provider = defaultdict(list)

    with open(CSV_FILE) as f:
        reader = csv.DictReader(f)
        for row in reader:
            provider = row["provider"].lower()
            keys_by_provider[provider].append(row["api_key"])

    return keys_by_provider

def get_random_key(provider):
    """Get random key for a provider (load balance)."""
    keys = load_all_keys()
    provider_keys = keys.get(provider.lower(), [])

    if not provider_keys:
        return None

    return random.choice(provider_keys)

def get_all_keys(provider):
    """Get all keys for a provider."""
    keys = load_all_keys()
    return keys.get(provider.lower(), [])

def print_summary():
    """Print key inventory."""
    keys = load_all_keys()
    print("🔑 API Key Inventory")
    print("=" * 40)
    for provider, key_list in sorted(keys.items()):
        print(f"{provider.upper():12} {len(key_list):2} keys")
    print(f"{'TOTAL':12} {sum(len(k) for k in keys.values()):2} keys")

if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        provider = sys.argv[1]
        if len(sys.argv) > 2 and sys.argv[2] == "all":
            print(f"All keys for {provider}:")
            for key in get_all_keys(provider):
                print(f"  {key}")
        else:
            key = get_random_key(provider)
            print(key if key else f"No keys for {provider}")
    else:
        print_summary()
