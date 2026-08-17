#!/bin/bash
LOG="$HOME/Library/Logs/jesse/jesse.log"
JESSE_DIR="$HOME/Documents/jesse"
VENV="$HOME/Documents/Codex/2026-05-28/is-git-installed/oss-bots/jesse-env"
PYTHON="$HOME/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none/bin/python3.12"

export PATH="/Applications/Postgres.app/Contents/Versions/18/bin:${VENV}/bin:/usr/local/bin:/usr/bin:/bin"
export HOME="/Users/aryanagarwal"

# Wait for Postgres
for i in $(seq 1 30); do
    pg_isready -q 2>/dev/null && break
    sleep 2
done

cd "$JESSE_DIR"
exec "$PYTHON" run_jesse.py
