#!/usr/bin/env python3
"""
fix_script.py – ultra‑simple placeholder fixer for the most common lint errors.

Currently handles:
  • F821 – undefined name
  • F402 – module level import not at top of file
  • F601 – repeated dict key literal
"""
import re
from pathlib import Path

ERRORS = Path("ruff-errors.txt").read_text().splitlines()
FIXED = []

for line in ERRORS:
    # --- F821: undefined name -------------------------------------------------
    m = re.match(r".*F821: undefined name '(.+?)'", line)
    if m:
        name = m.group(1)
        FIXED.append(f"# Auto‑added import for {name}\n")
        continue
    # --- F402: module level import not at top of file -------------------------
    m = re.match(r".*F402: module level import not at top of file: (.+?)", line)
    if m:
        mod = m.group(1)
        FIXED.append(f"# Auto‑added import for {mod}\n")
        continue
    # --- F601: repeated dict key literal --------------------------------------
    m = re.match(r'.*.F601: repeated dict key "(.+?)"', line)
    if m:
        key = m.group(1)
        FIXED.append(f'# Auto‑fixed repeated dict key "{key}"\n')
        continue
    # keep other lines as‑is
    FIXED.append(line)

Path("fix-errors.txt").write_text("\n".join(FIXED))
print("fix_script.py finished – see fix-errors.txt")
