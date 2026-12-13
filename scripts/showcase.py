"""Export a workspace as a showcase folder in the repository, restore one, and record or replay its scenarios
(Master Spec FR-17, NFR-06; Blueprint WP13-WP14, "every model call is replayable").

    .venv/bin/python scripts/showcase.py export workspaces/<slug> showcase_projects/s1_expense_tracker [--replace]
                                                [--scenarios recorded.json]
    .venv/bin/python scripts/showcase.py import showcase_projects/s1_expense_tracker --slug s1_restored [--baseline N]
    .venv/bin/python scripts/showcase.py record scenarios.json --workspaces <empty folder> [--start <export folder>]
    .venv/bin/python scripts/showcase.py verify showcase_projects/s2_ar_manager [--keep]

export reads the workspace only (its latest baseline, its logs, its git history and its recorded answers) and
refuses to write anything if a credential is found. import creates workspaces/<slug> with every baseline (or as it
was at baseline N, with the recorded answers); it never overwrites.

record runs the scenarios with live model calls in record mode (a daily-budget check runs between steps) and
writes <scenarios>.recorded.json with the outcome of each scenario. verify restores the start of the recorded
scenarios in a temporary folder, replays them with FINAGENT_LLM_MODE=replay (no key, no network: every answer comes
from the recording) and compares the outcome with the recording; it exits with 1 on any difference.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from finagent.orchestrator.showcase_export import (REPLAY, SCENARIOS, ShowcaseError, export_showcase,  # noqa: E402
                                                   import_showcase, restore_cache)


def say(line: str) -> None:
    print(time.strftime("%H:%M:%S"), line, flush=True)


def daily_usage() -> float:
    """Today's spend on the configured OpenRouter key (the key is sent in a header, never printed)."""
    import requests
    from finagent.llm.config import load_config
    response = requests.get("https://openrouter.ai/api/v1/key", timeout=30,
                            headers={"Authorization": f"Bearer {load_config().require_api_key()}"})
    response.raise_for_status()
    return float(response.json()["data"].get("usage_daily") or 0)


def prepare(definition: dict, root: Path, start: Path | None) -> Path | None:
    """The scenario's starting workspace: restored at its start baseline, or none when the first step creates it.
    Returns the folder whose recorded answers a newly created workspace receives."""
    import showcase_scenarios as sc
    if definition.get("start_baseline") is not None:
        if start is None:
            raise ShowcaseError("these scenarios start from a baseline: give the export folder that holds it")
        import_showcase(start, root, definition["slug"], baseline=int(definition["start_baseline"]))
        return None
    if definition["scenarios"][0]["steps"][0]["do"] != "create":
        raise sc.ScenarioError("scenarios without a start baseline must begin with a 'create' step")
    root.mkdir(parents=True, exist_ok=True)
    return start


def record(args) -> int:
    import showcase_scenarios as sc
    definition = json.loads(args.scenarios.read_text(encoding="utf-8"))
    root = args.workspaces.resolve()
    if (root / definition["slug"]).exists():
        raise ShowcaseError(f"{root / definition['slug']} already exists; record into an empty folder")
    prepare(definition, root, args.start)
    spent = daily_usage()
    say(f"daily usage before recording: USD {spent:.2f} (stop above {args.budget_stop:.2f})")

    def between(label: str) -> None:
        usage = daily_usage()
        if usage > args.budget_stop:
            raise sc.ScenarioError(f"budget stop after {label}: USD {usage:.2f} > {args.budget_stop:.2f}")

    results = sc.run_scenarios(definition, root, "record", say, between, only=args.only)
    definition["recorded"] = {"date": time.strftime("%Y-%m-%d"), "model": _model(),
                              "cost_usd": round(daily_usage() - spent, 4)}
    definition["expected"] = {**definition.get("expected", {}), **results}
    target = args.scenarios.with_suffix(".recorded.json")
    target.write_text(json.dumps(definition, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    say(f"recorded {len(results)} scenario(s) into {root / definition['slug']}; outcome in {target}")
    return 0


def _model() -> str:
    from finagent.llm.config import load_config
    return load_config().model


def verify(args) -> int:
    import showcase_scenarios as sc
    folder = args.folder.resolve()
    path = folder / REPLAY / SCENARIOS
    if not path.is_file():
        raise ShowcaseError(f"{folder} has no {REPLAY}/{SCENARIOS}: it was not recorded")
    definition = json.loads(path.read_text(encoding="utf-8"))
    root = Path(tempfile.mkdtemp(prefix="finagent-replay-"))
    try:
        cache_source = prepare(definition, root / "workspaces", folder)
        if cache_source is not None:                    # the first step creates the workspace: give it the answers
            original_create = sc.Studio.create

            def create_with_cache(self, project):
                original_create(self, project)
                restore_cache(cache_source, self.workspace())
            sc.Studio.create = create_with_cache
        results = sc.run_scenarios(definition, root / "workspaces", "replay", say, only=args.only)
        expected = {k: v for k, v in definition.get("expected", {}).items() if not args.only or k in args.only}
        problems = sc.compare(expected, results)
        for scenario, result in results.items():
            say(f"{scenario}: {result['calls']['from_cache']}/{result['calls']['calls']} answers from the recording, "
                f"baseline-{result['outcome']['baseline']}, tests {result['outcome']['tests']}, {result['seconds']} s")
        if problems:
            for problem in problems:
                say(f"DIFFERENCE {problem}")
            return 1
        say(f"replay reproduced all {len(results)} recorded scenario(s) of {folder.name} without a model call")
        return 0
    finally:
        if args.keep:
            say(f"kept the replayed workspace in {root}")
        else:
            shutil.rmtree(root, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="export a workspace's approved deliverables")
    export.add_argument("workspace", type=Path)
    export.add_argument("target", type=Path)
    export.add_argument("--replace", action="store_true", help="overwrite an earlier export in the target")
    export.add_argument("--scenarios", type=Path, help="recorded scenarios to include in replay/")
    restore = commands.add_parser("import", help="restore a workspace from an exported folder")
    restore.add_argument("folder", type=Path)
    restore.add_argument("--slug", required=True)
    restore.add_argument("--workspaces", type=Path, default=PROJECT_ROOT / "workspaces")
    restore.add_argument("--baseline", type=int, help="restore the workspace as it was at this baseline")
    rec = commands.add_parser("record", help="run scenarios with live model calls and record every answer")
    rec.add_argument("scenarios", type=Path)
    rec.add_argument("--workspaces", type=Path, required=True, help="an empty folder for the recorded workspace")
    rec.add_argument("--start", type=Path, help="export folder holding the start baseline")
    rec.add_argument("--only", nargs="*", help="scenario ids to run (default: all)")
    rec.add_argument("--budget-stop", type=float, default=6.0, help="stop when today's spend exceeds this (USD)")
    check = commands.add_parser("verify", help="replay a showcase's scenarios without a key and compare")
    check.add_argument("folder", type=Path)
    check.add_argument("--only", nargs="*", help="scenario ids to replay (default: all)")
    check.add_argument("--keep", action="store_true", help="keep the replayed workspace for inspection")
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            scenarios = json.loads(args.scenarios.read_text(encoding="utf-8")) if args.scenarios else None
            result = export_showcase(args.workspace, args.target, replace=args.replace, scenarios=scenarios)
            print(f"Exported baseline-{result.baseline} of {args.workspace} to {result.target} "
                  f"({len(result.files)} files).")
            for warning in result.warnings:
                print(f"Note: {warning}")
        elif args.command == "import":
            workspace = import_showcase(args.folder, args.workspaces, args.slug, baseline=args.baseline)
            print(f"Restored {workspace.project} as {workspace.root}"
                  + (f" at baseline-{args.baseline}" if args.baseline is not None else "") + ". Open it in FinAgent Studio.")
        elif args.command == "record":
            return record(args)
        else:
            return verify(args)
    except ShowcaseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:                   # a scenario that cannot continue: say where, keep the workspace
        if type(exc).__name__ != "ScenarioError":
            raise
        print(f"Scenario stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
