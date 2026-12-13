"""Preview with demo data: scripts/preview_app.py --seed runs a seed script through the app's own code, in the
sandbox and the temporary copy, before the app starts (showcase of a generated app without touching its workspace)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from finagent.orchestrator.demo_seed import SeedError, run_seed
from finagent.orchestrator.sandbox import sandbox_enabled
from finagent.orchestrator.test_run import runner_python

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

STORE = '''import json
from pathlib import Path

DATA_FILE_PATH = "data/app.json"


def save(record: dict) -> None:
    path = Path(DATA_FILE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(path.read_text()) if path.exists() else {"records": []}
    data["records"].append(record)
    path.write_text(json.dumps(data))
'''


def _copy(tmp_path: Path, seed_text: str) -> tuple[Path, Path, Path, dict[str, str]]:
    kept = tmp_path / "kept"                        # where the app and its seed are kept (never written)
    (kept / "src").mkdir(parents=True)
    (kept / "src" / "store.py").write_text(STORE)
    (kept / "seed_demo.py").write_text(seed_text)
    run = (tmp_path / "run").resolve()
    project, home = run / "project", run / "home"
    shutil.copytree(kept / "src", project / "src")
    home.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LANG": "C.UTF-8",
           "PYTHONPATH": str(project), "PYTHONDONTWRITEBYTECODE": "1"}
    return kept, project, run, env


def test_seed_creates_data_through_the_app_code_in_the_copy(tmp_path):
    seed = "from src.store import save\nsave({'client': 'Example AG'})\nprint('seeded 1 record')\n"
    kept, project, run, env = _copy(tmp_path, seed)

    output = run_seed(kept / "seed_demo.py", project, run, runner_python(), env)

    assert output == "seeded 1 record"
    assert json.loads((project / "data" / "app.json").read_text()) == {"records": [{"client": "Example AG"}]}
    assert not (kept / "data").exists()             # the kept app folder is untouched
    assert (run / "seed" / "seed_demo.py").is_file()  # ran from the copy, not from where it is kept


def test_a_failing_seed_stops_with_its_output(tmp_path):
    kept, project, run, env = _copy(tmp_path, "raise SystemExit('data file already exists')\n")

    with pytest.raises(SeedError, match="data file already exists"):
        run_seed(kept / "seed_demo.py", project, run, runner_python(), env)


@pytest.mark.skipif(not sandbox_enabled(), reason="the OS sandbox is not available")
def test_the_seed_cannot_write_outside_the_temporary_copy(tmp_path):
    outside = tmp_path / "outside.txt"
    kept, project, run, env = _copy(tmp_path, f"open({str(outside)!r}, 'w').write('x')\n")

    with pytest.raises(SeedError):
        run_seed(kept / "seed_demo.py", project, run, runner_python(), env)
    assert not outside.exists()


def test_the_seed_receives_the_as_of_date(tmp_path):
    seed = "import sys\nprint('as of', sys.argv[1])\n"
    kept, project, run, env = _copy(tmp_path, seed)

    assert run_seed(kept / "seed_demo.py", project, run, runner_python(), env, ["2026-01-31"]) == "as of 2026-01-31"


def test_preview_app_uses_the_shared_seed_runner():
    source = (Path(__file__).resolve().parent.parent / "scripts" / "preview_app.py").read_text(encoding="utf-8")
    assert "from finagent.orchestrator.demo_seed import SeedError, run_seed" in source
    assert "def run_seed" not in source
