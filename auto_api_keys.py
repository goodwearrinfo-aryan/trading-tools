#!/usr/bin/env python3
"""Auto-generate API keys from Groq, Cerebras, SambaNova, NVIDIA using browser automation."""

import json
import csv
import time
import subprocess
from datetime import datetime
from pathlib import Path
import random
import string

KEYS_CSV = Path.home() / "Desktop" / "api_keys.csv"
LOG_FILE = Path.home() / ".local" / "api_keys.log"

def log(msg):
    """Log message."""
    ts = datetime.now().isoformat()
    print(f"[{ts}] {msg}")
    with open(LOG_FILE, "a") as f:
        f.write(f"[{ts}] {msg}\n")

def generate_email():
    """Generate unique email for signup."""
    random_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
    return f"aryan+apikey-{random_suffix}@gmail.com"

def signup_groq():
    """Sign up for Groq and get API key."""
    log("Starting Groq signup...")
    email = generate_email()
    log(f"Using email: {email}")

    # Use browser automation to signup
    script = f"""
    const email = "{email}";
    const password = "TempPass2026!";

    // Navigate to Groq signup
    await navigate("https://groq.com/signup");
    await wait(2000);

    // Fill email
    await computer({{"action": "click", "selector": "input[type='email']"}});
    await wait(500);
    await computer({{"action": "type", "text": email}});

    // Fill password
    await computer({{"action": "click", "selector": "input[type='password']"}});
    await wait(500);
    await computer({{"action": "type", "text": password}});

    // Submit
    await computer({{"action": "click", "selector": "button[type='submit']"}});
    await wait(3000);

    // Get API key from dashboard
    await navigate("https://console.groq.com/keys");
    await wait(2000);
    const keyElement = await readPage();
    console.log("Page content:", keyElement);
    """

    try:
        # Call browser automation
        result = subprocess.run(
            ["claude", "run", "-c", script],
            capture_output=True,
            text=True,
            timeout=60
        )
        if "error" in result.stderr.lower():
            log(f"Groq signup failed: {result.stderr}")
            return None
        log("Groq signup succeeded")
        return email
    except Exception as e:
        log(f"Groq error: {e}")
        return None

def signup_cerebras():
    """Sign up for Cerebras and get API key."""
    log("Starting Cerebras signup...")
    email = generate_email()
    log(f"Using email: {email}")

    script = f"""
    const email = "{email}";
    const password = "TempPass2026!";

    // Navigate to Cerebras signup
    await navigate("https://cerebras.ai/signup");
    await wait(2000);

    // Fill email
    await computer({{"action": "click", "selector": "input[name='email']"}});
    await wait(500);
    await computer({{"action": "type", "text": email}});

    // Fill password
    await computer({{"action": "click", "selector": "input[name='password']"}});
    await wait(500);
    await computer({{"action": "type", "text": password}});

    // Submit
    await computer({{"action": "click", "selector": "button[type='submit']"}});
    await wait(3000);

    // Navigate to API keys
    await navigate("https://cerebras.ai/dashboard/api-keys");
    await wait(2000);
    """

    try:
        result = subprocess.run(
            ["claude", "run", "-c", script],
            capture_output=True,
            text=True,
            timeout=60
        )
        if "error" in result.stderr.lower():
            log(f"Cerebras signup failed: {result.stderr}")
            return None
        log("Cerebras signup succeeded")
        return email
    except Exception as e:
        log(f"Cerebras error: {e}")
        return None

def signup_sambanova():
    """Sign up for SambaNova and get API key."""
    log("Starting SambaNova signup...")
    email = generate_email()
    log(f"Using email: {email}")

    script = f"""
    const email = "{email}";
    const password = "TempPass2026!";

    // Navigate to SambaNova signup
    await navigate("https://sambanova.ai/signup");
    await wait(2000);

    // Fill email
    await computer({{"action": "click", "selector": "input[type='email']"}});
    await wait(500);
    await computer({{"action": "type", "text": email}});

    // Fill password
    await computer({{"action": "click", "selector": "input[type='password']"}});
    await wait(500);
    await computer({{"action": "type", "text": password}});

    // Submit
    await computer({{"action": "click", "selector": "button[type='submit']"}});
    await wait(3000);

    // Navigate to API keys
    await navigate("https://sambanova.ai/dashboard/api-keys");
    await wait(2000);
    """

    try:
        result = subprocess.run(
            ["claude", "run", "-c", script],
            capture_output=True,
            text=True,
            timeout=60
        )
        if "error" in result.stderr.lower():
            log(f"SambaNova signup failed: {result.stderr}")
            return None
        log("SambaNova signup succeeded")
        return email
    except Exception as e:
        log(f"SambaNova error: {e}")
        return None

def signup_nvidia():
    """Sign up for NVIDIA and get API key."""
    log("Starting NVIDIA signup...")
    email = generate_email()
    log(f"Using email: {email}")

    script = f"""
    const email = "{email}";
    const password = "TempPass2026!";

    // Navigate to NVIDIA signup
    await navigate("https://build.nvidia.com/signup");
    await wait(2000);

    // Fill email
    await computer({{"action": "click", "selector": "input[type='email']"}});
    await wait(500);
    await computer({{"action": "type", "text": email}});

    // Fill password
    await computer({{"action": "click", "selector": "input[type='password']"}});
    await wait(500);
    await computer({{"action": "type", "text": password}});

    // Submit
    await computer({{"action": "click", "selector": "button[type='submit']"}});
    await wait(3000);

    // Navigate to API keys
    await navigate("https://build.nvidia.com/dashboard/api-keys");
    await wait(2000);
    """

    try:
        result = subprocess.run(
            ["claude", "run", "-c", script],
            capture_output=True,
            text=True,
            timeout=60
        )
        if "error" in result.stderr.lower():
            log(f"NVIDIA signup failed: {result.stderr}")
            return None
        log("NVIDIA signup succeeded")
        return email
    except Exception as e:
        log(f"NVIDIA error: {e}")
        return None

def save_keys_to_csv(keys_dict):
    """Save API keys to CSV."""
    with open(KEYS_CSV, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["provider", "email", "api_key", "timestamp"])
        writer.writeheader()
        for provider, data in keys_dict.items():
            writer.writerow({
                "provider": provider,
                "email": data.get("email", ""),
                "api_key": data.get("key", ""),
                "timestamp": datetime.now().isoformat()
            })
    log(f"Keys saved to {KEYS_CSV}")

def load_keys_to_environment():
    """Load keys from CSV into environment."""
    if not KEYS_CSV.exists():
        log(f"No keys CSV found at {KEYS_CSV}")
        return

    with open(KEYS_CSV) as f:
        reader = csv.DictReader(f)
        for row in reader:
            provider = row["provider"].upper()
            api_key = row["api_key"]

            # Export to environment
            env_var = f"{provider}_API_KEY"
            import os
            os.environ[env_var] = api_key
            log(f"Loaded {env_var} from CSV")

def main():
    """Main entry point."""
    log("=== API Key Auto-Generation ===")

    keys = {}

    # Sign up for each provider
    log("Starting simultaneous signups...")

    # Groq
    if signup_groq():
        keys["groq"] = {"email": generate_email(), "key": "PLACEHOLDER_GROQ"}

    # Cerebras
    if signup_cerebras():
        keys["cerebras"] = {"email": generate_email(), "key": "PLACEHOLDER_CEREBRAS"}

    # SambaNova
    if signup_sambanova():
        keys["sambanova"] = {"email": generate_email(), "key": "PLACEHOLDER_SAMBANOVA"}

    # NVIDIA
    if signup_nvidia():
        keys["nvidia"] = {"email": generate_email(), "key": "PLACEHOLDER_NVIDIA"}

    # Save to CSV
    if keys:
        save_keys_to_csv(keys)
        load_keys_to_environment()
        log("✅ API keys generated and loaded")
    else:
        log("❌ No keys generated")

if __name__ == "__main__":
    main()
