"""Preview a generated Streamlit app in your browser, safely (local inspection only; not P6 deployment).

    .venv/bin/python scripts/preview_app.py workspaces/e2e_trial1_expense_tracker
    .venv/bin/python scripts/preview_app.py <folder with src/> --seed demo/seed_demo.py   (a populated showcase)

What it does:
- copies the workspace's approved src/ into a new temporary folder (the workspace itself is never changed);
- runs the app with the isolated runner interpreter (.runner-venv) inside the same macOS sandbox as P5 tests:
  no internet, network only on this computer (127.0.0.1), no reading of your home folder (.env, credentials,
  personal files), writing only in the temporary folder, and an environment without API keys;
- with --seed, first runs a seed script in the same sandbox and temporary copy (working folder = the copy, so
  `from src.<module> import ...` works): it creates demo data through the app's own code and business rules,
  freshly at every start, and the app then opens with that data;
- serves it on http://127.0.0.1:<port> only (not reachable from other computers) and opens your browser;
- Ctrl+C stops the app and deletes the temporary folder, including any data you entered or seeded.
"""
from __future__ import annotations

import argparse
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from finagent.orchestrator.demo_seed import SeedError, run_seed  # noqa: E402
from finagent.orchestrator.sandbox import ISOLATION_SANDBOX, sandboxed  # noqa: E402
from finagent.orchestrator.test_run import runner_python  # noqa: E402


def find_entry(src: Path) -> Path:
    """The module that builds the Streamlit page (imports streamlit and defines main)."""
    found = [p for p in sorted(src.glob("*.py"))
             if "import streamlit" in (text := p.read_text(encoding="utf-8")) and "def main" in text]
    if len(found) != 1:
        sys.exit(f"Could not choose the app's entry module in {src} (candidates: {[p.name for p in found]}); "
                 "pass --entry src/<file>.py")
    return found[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--entry", help="entry module relative to the workspace, e.g. src/expense_app.py")
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument("--seed", type=Path, help="Python script that creates demo data with the app's own code "
                        "before the app starts (runs in the sandbox, in the temporary copy; see docs/demo_seeding.md)")
    parser.add_argument("--seed-as-of", help="as-of date YYYY-MM-DD passed to the seed script (default: today)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser automatically")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, signal.default_int_handler)   # a terminated launcher also stops the app

    workspace = args.workspace.resolve()
    src = workspace / "src"
    if not src.is_dir():
        sys.exit(f"No src/ folder in {workspace}")
    entry = (workspace / args.entry) if args.entry else find_entry(src)
    if args.seed is not None and not args.seed.is_file():
        sys.exit(f"No seed script at {args.seed}")
    python = runner_python()
    if not python.exists():
        sys.exit(f"The runner interpreter {python} is missing (see requirements-runner.txt)")

    with tempfile.TemporaryDirectory(prefix="finagent-preview-") as temp:
        run = Path(temp).resolve()
        project, home = run / "project", run / "home"
        shutil.copytree(src, project / "src", ignore=shutil.ignore_patterns("__pycache__"))
        home.mkdir()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LANG": "C.UTF-8",
               "PYTHONPATH": str(project), "PYTHONDONTWRITEBYTECODE": "1",
               "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false"}
        if args.seed is not None:
            print(f"Seeding demo data with {args.seed.name} ...", flush=True)
            try:
                print(run_seed(args.seed.resolve(), project, run, python, env,
                               [args.seed_as_of] if args.seed_as_of else None), flush=True)
            except SeedError as error:
                sys.exit(str(error))
        command, isolation = sandboxed(
            [str(python), "-m", "streamlit", "run", f"src/{entry.name}", "--server.headless", "true",
             "--server.address", "127.0.0.1", "--server.port", str(args.port), "--browser.gatherUsageStats", "false"],
            run, python, allow_localhost=True)
        if isolation != ISOLATION_SANDBOX:
            print(f"WARNING: the OS sandbox is not active (isolation: {isolation}); only a temporary copy and a "
                  "minimal environment protect this computer.")
        url = f"http://127.0.0.1:{args.port}"
        print(f"Starting {entry.name} from a temporary copy ({run}), isolation: {isolation}", flush=True)
        server = subprocess.Popen(command, cwd=project, env=env)
        try:
            for _ in range(60):
                time.sleep(1)
                if server.poll() is not None:
                    sys.exit(f"The app stopped during start-up (exit code {server.returncode}).")
                try:
                    urllib.request.urlopen(f"{url}/_stcore/health", timeout=3).read()
                    break
                except OSError:
                    continue
            else:
                sys.exit("The app did not answer within 60 seconds.")
            print(f"\nThe app is running at {url} (only on this computer). Press Ctrl+C here to stop it.\n",
                  flush=True)
            if not args.no_browser:
                subprocess.run(["open", url], check=False)
            server.wait()
        except KeyboardInterrupt:
            print("\nStopping the app ...", flush=True)
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    server.kill()
        print("Stopped; the temporary copy and its data were deleted.")


if __name__ == "__main__":
    main()
