#!/usr/bin/env python3
"""Semi-automated signup for real API keys with user CAPTCHA solving."""

import csv
import time
from pathlib import Path

BASE_EMAIL = "aryan@gmail.com"
PROVIDERS = {
    "groq": {
        "url": "https://groq.com/signup",
        "api_keys_url": "https://console.groq.com/keys",
        "name": "Groq"
    },
    "cerebras": {
        "url": "https://cerebras.ai/signup",
        "api_keys_url": "https://cerebras.ai/dashboard/api-keys",
        "name": "Cerebras"
    },
    "sambanova": {
        "url": "https://sambanova.ai/signup",
        "api_keys_url": "https://sambanova.ai/dashboard/api-keys",
        "name": "SambaNova"
    },
    "nvidia": {
        "url": "https://build.nvidia.com/signup",
        "api_keys_url": "https://build.nvidia.com/dashboard/api-keys",
        "name": "NVIDIA"
    }
}

SIGNUP_GUIDE = """
╔════════════════════════════════════════════════════════════════════╗
║              SEMI-AUTOMATED API KEY SIGNUP GUIDE                   ║
╚════════════════════════════════════════════════════════════════════╝

This script will guide you through signing up for API keys.
You'll use Gmail aliases that all route to: {email}

INSTRUCTIONS FOR EACH SIGNUP:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. The script will OPEN each provider's signup page
2. You'll SEE a signup form (email, password, etc.)
3. Follow on-screen prompts:
   - Fill email: aryan+provider-NN@gmail.com (shown in script)
   - Create password: Use any strong password
   - Solve CAPTCHA: **YOU must do this manually**
4. Complete signup → Check your email at gmail.com
5. Verify email address (click link in email)
6. Go to API keys page (shown in script)
7. Create/copy API key
8. Paste key back into script when prompted

EMAIL VERIFICATION:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
All emails route to: {email}
Check for verification links here:
  → gmail.com/mail/u/0/#inbox

READY? Press Enter to start...
""".format(email=BASE_EMAIL)

def signup_provider(provider_key, email_alias, num):
    """Guide user through signup for one provider."""
    provider = PROVIDERS[provider_key]

    print(f"\n{'='*70}")
    print(f"📧 {provider['name'].upper()} - Key #{num}")
    print(f"{'='*70}")
    print(f"\nEmail to use: {email_alias}")
    print(f"\nSteps:")
    print(f"  1. Opening {provider['name']} signup page...")
    print(f"  2. Fill in email: {email_alias}")
    print(f"  3. Create a password (any strong password)")
    print(f"  4. ⚠️  Solve CAPTCHA (you do this)")
    print(f"  5. Complete signup")
    print(f"  6. Check gmail.com for verification link")
    print(f"  7. Click verification link")
    print(f"  8. Go to API keys page")
    print(f"  9. Create/copy your API key")
    print(f"  10. Paste key here when ready")

    print(f"\n📍 Opening: {provider['url']}")
    print(f"💡 Tip: Open this in your browser: {provider['url']}")

    input("\n✓ Press Enter when signup is COMPLETE and you have the API key...")

    api_key = input(f"\n🔑 Paste your {provider['name']} API key here: ").strip()

    if not api_key:
        print(f"❌ No key provided, skipping {provider['name']}")
        return None

    print(f"✅ {provider['name']} key saved!")
    return api_key

def main():
    """Main signup flow."""
    print(SIGNUP_GUIDE)
    input("Press Enter to continue...")

    results = []
    provider_count = {"groq": 0, "cerebras": 0, "sambanova": 0, "nvidia": 0}

    # Do first key from each provider
    for provider_key in PROVIDERS.keys():
        provider_count[provider_key] += 1
        email = f"aryan+{provider_key}-{provider_count[provider_key]:02d}@gmail.com"

        api_key = signup_provider(provider_key, email, provider_count[provider_key])
        if api_key:
            results.append({
                "provider": provider_key,
                "email": email,
                "api_key": api_key,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S")
            })

        cont = input(f"\n🔄 Continue to next provider? (y/n): ").strip().lower()
        if cont != 'y':
            break

    # Save results
    if results:
        csv_file = Path.home() / "Desktop" / "api_keys.csv"

        # Read existing
        existing = []
        if csv_file.exists():
            with open(csv_file) as f:
                reader = csv.DictReader(f)
                existing = list(reader)

        # Append new
        all_rows = existing + results

        # Write back
        with open(csv_file, 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=['provider', 'email', 'api_key', 'timestamp'])
            writer.writeheader()
            writer.writerows(all_rows)

        print(f"\n✅ Saved {len(results)} real API keys to {csv_file}")
        print(f"📊 Total keys in CSV: {len(all_rows)}")
    else:
        print("\n❌ No keys collected")

if __name__ == "__main__":
    main()
