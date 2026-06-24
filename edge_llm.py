"""Free-LLM access for the edge-bots helper agents — $0 metered, NEVER the paid key.

Reuses the polymarket project's llm_client (the free provider chain: Groq → Cerebras →
SambaNova → NVIDIA → public → local Ollama floor). Loads that project's .env into the
environment first (launchd starts with a bare env, so the free keys must be injected),
then exposes a thin chat() with HONEST provenance — which model actually served and
whether it was a weak fallback/floor (the candela lesson: free-LLM output is commentary,
never conviction, and a floor answer must be discounted).
"""
import os, sys
from pathlib import Path

PM = Path.home() / "Documents/polymarket"


def _load_env():
    env = PM / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


_load_env()
if str(PM) not in sys.path:
    sys.path.insert(0, str(PM))

try:
    import llm_client                      # the free chain
    _OK = True
except Exception:
    _OK = False


def available() -> bool:
    return _OK


def chat(prompt: str, system: str = "", max_tokens: int = 600):
    """Returns (text, provenance). provenance = served_by model + fallback flag, or an
    honest marker if the free chain is unreachable (so the caller never mistakes a
    deterministic fallback for a real model read)."""
    if not _OK:
        return None, {"served_by": "none", "served_fallback": True, "error": "llm_client import failed"}
    try:
        msgs = ([{"role": "system", "content": system}] if system else []) + \
               [{"role": "user", "content": prompt}]
        text = llm_client.chat(msgs, max_tokens=max_tokens)     # returns assistant text
        prov = llm_client.provenance()                          # {served_by, served_model, served_fallback}
        return text, {"served_by": prov.get("served_by") or "?",
                      "served_model": prov.get("served_model"),
                      "served_fallback": bool(prov.get("served_fallback"))}
    except Exception as e:
        return None, {"served_by": "none", "served_fallback": True, "error": f"{type(e).__name__}: {e}"}
