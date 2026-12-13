#!/usr/bin/env bash
# One-command setup on a fresh macOS machine or clean checkout (README "Setup"). Safe to run again.
#   scripts/setup.sh            Studio environment (.venv) and the isolated runner for generated code (.runner-venv)
# It never creates or edits .env: copy .env.example to .env and add your key yourself (replay mode needs none).
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-}"
if [ -z "$PYTHON" ]; then
  for candidate in python3.13 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 13))'; then
      PYTHON="$candidate"; break
    fi
  done
fi
if [ -z "$PYTHON" ]; then
  echo "Python 3.13 is required: brew install python@3.13, then run scripts/setup.sh again." >&2
  exit 1
fi
echo "Using $("$PYTHON" --version) ($(command -v "$PYTHON"))"

if [ ! -x .venv/bin/python ]; then
  echo "Creating .venv (FinAgent Studio)"
  "$PYTHON" -m venv .venv
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt

if [ ! -x .runner-venv/bin/python ]; then
  echo "Creating .runner-venv (runs generated code: tests, smoke tests, launches)"
  "$PYTHON" -m venv .runner-venv
fi
.runner-venv/bin/python -m pip install --quiet --upgrade pip
.runner-venv/bin/python -m pip install --quiet -r requirements-runner.txt

command -v plantuml >/dev/null 2>&1 || echo "Optional: brew install plantuml (rendered UML diagrams in P2/P3)."
[ -f .env ] || echo "Optional: cp .env.example .env and add OPENROUTER_API_KEY for live/record mode (replay needs no key)."

.venv/bin/python scripts/preflight.py
