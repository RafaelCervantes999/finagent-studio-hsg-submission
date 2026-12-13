"""Check that this machine is ready for FinAgent Studio: Python, packages, git, the runner environment for
generated code, the sandbox, PlantUML and model access (the key's presence only; its value is never shown).

    .venv/bin/python scripts/preflight.py        # exit 0: ready; 1: a required item is missing (with its fix)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    if sys.version_info < (3, 13):
        print(f"[MISSING] Python 3.13 for Studio: this is Python {sys.version.split()[0]} at {sys.executable}\n"
              "        fix: install Python 3.13 (brew install python@3.13), then scripts/setup.sh\n"
              "Not ready: 1 required item(s) missing (see 'fix' above).")
        return 1
    try:
        from finagent.preflight import report, run_checks
    except ImportError as exc:                 # run before scripts/setup.sh, or with a Python outside .venv
        print(f"[MISSING] Studio packages (requirements.txt): {exc.name} is not installed for {sys.executable}\n"
              "        fix: scripts/setup.sh, then run .venv/bin/python scripts/preflight.py\n"
              "Not ready: 1 required item(s) missing (see 'fix' above).")
        return 1
    checks = run_checks()
    print(report(checks))
    return 0 if all(c.ok for c in checks if c.required) else 1


if __name__ == "__main__":
    sys.exit(main())
