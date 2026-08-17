#!/Users/aryanagarwal/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none/bin/python3.12
"""Wrapper that activates the jesse venv then runs jesse run."""
import sys, os

# Activate venv site-packages
VENV = "/Users/aryanagarwal/Documents/Codex/2026-05-28/is-git-installed/oss-bots/jesse-env"
site_pkgs = f"{VENV}/lib/python3.12/site-packages"
# Put venv site-packages first so the right jesse is found
sys.path.insert(0, site_pkgs)
# Also clear any paths that include the system jesse
sys.path = [p for p in sys.path if "Python/3.14" not in p and "Python/Versions/3.14" not in p]
sys.path.insert(0, site_pkgs)

os.environ["VIRTUAL_ENV"] = VENV
os.chdir("/Users/aryanagarwal/Documents/jesse")

import re
sys.argv = ["jesse", "run"]
from jesse.__init__ import cli
sys.exit(cli())
