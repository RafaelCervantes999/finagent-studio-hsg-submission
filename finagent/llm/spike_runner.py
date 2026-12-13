"""Command-line runner for the WP1 model spike.

Run from the project root, for example:
  python -m finagent.llm.spike_runner --mode replay
  python -m finagent.llm.spike_runner --mode record --runs 2
  python -m finagent.llm.spike_runner --mode record --cases ra_vague_idea,coordinator_impact --runs 1

Results are written to docs/spike/: spike_results.json, spike_results.md,
cache/ (recorded answers, for free and exact replay) and events.jsonl.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from finagent.llm.config import PROJECT_ROOT, LLMConfig, load_config
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.llm.spike import (
    MAX_CALLS_PER_CASE,
    CaseOutcome,
    SpikeBudget,
    SpikeCase,
    SpikeMetrics,
    SpikeReport,
    compute_metrics,
    run_spike,
)
from finagent.llm.spike_cases import SPIKE_CASES

DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "docs" / "spike"
JSON_NAME = "spike_results.json"
MARKDOWN_NAME = "spike_results.md"


# ---------- command-line arguments ----------

def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m finagent.llm.spike_runner",
        description="Run the WP1 model spike: agent scenarios through the LLM gateway.",
    )
    parser.add_argument("--mode", choices=["live", "record", "replay"], default=None,
                        help="Override FINAGENT_LLM_MODE for this run.")
    parser.add_argument("--runs", type=positive_int, default=2, help="Runs per scenario (default 2).")
    parser.add_argument("--cases", default="", help="Comma-separated scenario ids (default: all 8).")
    parser.add_argument("--max-calls", type=positive_int, default=40, help="Hard call limit (default 40).")
    parser.add_argument("--max-cost", type=float, default=0.05, help="Hard cost limit in USD (default 0.05).")
    parser.add_argument("--max-tokens", type=positive_int, default=2048, help="max_tokens per call (default 2048).")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="Where results are saved.")
    parser.add_argument("--yes", action="store_true", help="Skip the confirmation before paid calls.")
    return parser.parse_args(argv)


def select_cases(text: str) -> list[SpikeCase]:
    """All scenarios, or only the comma-separated ids given."""
    if not text.strip():
        return list(SPIKE_CASES)
    by_id = {case.id: case for case in SPIKE_CASES}
    wanted = [part.strip() for part in text.split(",") if part.strip()]
    unknown = [case_id for case_id in wanted if case_id not in by_id]
    if unknown:
        raise ValueError(f"unknown scenario id(s): {', '.join(unknown)}. Known: {', '.join(by_id)}")
    return [by_id[case_id] for case_id in wanted]


# ---------- summaries and formatting ----------

def decision_label(outcome: CaseOutcome) -> str:
    if outcome.actual_action is None:
        return "error"
    if outcome.actual_action == "tool":
        return f"tool:{outcome.actual_tool}"
    return outcome.actual_action


def per_case_summary(outcomes: Sequence[CaseOutcome], cases: Sequence[SpikeCase]) -> list[dict[str, Any]]:
    """One row per scenario: how often it was right, repaired, failed, and what it decided."""
    rows = []
    for case in cases:
        mine = [o for o in outcomes if o.case_id == case.id]
        if not mine:
            continue
        live = [o.latency_seconds for o in mine if o.attempts and not o.from_cache]
        rows.append({
            "id": case.id,
            "purpose": case.purpose,
            "runs": len(mine),
            "correct": sum(o.action_correct for o in mine),
            "schema_valid_first": sum(o.schema_valid_first for o in mine),
            "repaired": sum(o.repaired for o in mine),
            "errors": sum(o.error is not None for o in mine),
            "avg_total_tokens": sum(o.total_tokens for o in mine) / len(mine),
            "avg_latency_seconds": (sum(live) / len(live)) if live else None,
            "actions_seen": dict(Counter(decision_label(o) for o in mine)),
        })
    return rows


def format_outcome(index: int, total: int, outcome: CaseOutcome) -> str:
    """One progress line per scenario run."""
    mark = "OK " if outcome.action_correct else ("ERR" if outcome.error else "NO ")
    cost = "cached" if outcome.from_cache else f"${outcome.billed_cost_usd:.6f}"
    return (
        f"[{index:>2}/{total}] run {outcome.run}  {outcome.case_id:<26} {decision_label(outcome):<26} "
        f"{mark} {outcome.total_tokens:>5} tok  {outcome.latency_seconds:>5.2f}s  {cost}"
    )


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _secs(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f} s"


def build_report_data(meta: dict[str, Any], report: SpikeReport, metrics: SpikeMetrics,
                      rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "meta": meta,
        "stopped_early": report.stopped_early,
        "metrics": metrics.model_dump(),
        "per_case": rows,
        "outcomes": [o.model_dump() for o in report.outcomes],
    }


def render_markdown(data: dict[str, Any]) -> str:
    """Readable report for the repository and the individual reports."""
    meta, m = data["meta"], data["metrics"]
    lines = [
        "# WP1 model spike results",
        "",
        f"- Generated (UTC): {meta['generated_at']}",
        f"- Model: `{meta['model']}`",
        f"- Mode: {meta['mode']} | Runs: {meta['runs']} | Scenarios: {len(meta['cases'])} "
        f"| max_tokens: {meta['max_tokens']}",
        f"- Budget: {meta['budget']['max_calls']} calls, ${meta['budget']['max_cost_usd']:.2f} "
        f"| Stopped early: {data['stopped_early'] or 'no'}",
        "",
        "## Summary metrics",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Scenario runs | {m['cases_run']} |",
        f"| API calls (including repairs) | {m['calls_made']} |",
        f"| JSON valid, first reply | {_pct(m['json_valid_first_rate'])} |",
        f"| Schema valid, first reply | {_pct(m['schema_valid_first_rate'])} |",
        f"| Schema valid, after repair | {_pct(m['schema_valid_final_rate'])} |",
        f"| Decision correct | {_pct(m['action_correct_rate'])} |",
        f"| Repair rate | {_pct(m['repair_rate'])} |",
        f"| Error rate | {_pct(m['error_rate'])} |",
        f"| Truncation rate | {_pct(m['truncation_rate'])} |",
        f"| Avg total tokens per scenario | {m['avg_total_tokens']:.0f} |",
        f"| Avg reasoning tokens per scenario | {m['avg_reasoning_tokens']:.0f} |",
        f"| Largest single completion | {m['max_call_completion_tokens']} tokens |",
        f"| Avg latency (live calls) | {_secs(m['avg_latency_seconds'])} |",
        f"| p95 latency (live calls) | {_secs(m['p95_latency_seconds'])} |",
        f"| Total billed cost | ${m['total_billed_cost_usd']:.6f} |",
        f"| Avg cost per scenario | ${m['avg_cost_per_case_usd']:.6f} |",
        "",
        "## Per scenario",
        "",
        "| Scenario | Tests | Correct | First-try schema | Repaired | Errors | Avg tokens | Avg latency | Decisions seen |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in data["per_case"]:
        seen = ", ".join(f"{label} x{count}" for label, count in row["actions_seen"].items())
        lines.append(
            f"| `{row['id']}` | {row['purpose']} | {row['correct']}/{row['runs']} "
            f"| {row['schema_valid_first']}/{row['runs']} | {row['repaired']} | {row['errors']} "
            f"| {row['avg_total_tokens']:.0f} | {_secs(row['avg_latency_seconds'])} | {seen} |"
        )
    lines += [
        "",
        "## Recommendation",
        "",
        f"- `FINAGENT_MAX_TOKENS`: {m['recommended_max_tokens']} "
        "(twice the largest single completion, rounded up to 256, minimum 1024).",
    ]
    return "\n".join(lines) + "\n"


def write_reports(data: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / JSON_NAME
    markdown_path = output_dir / MARKDOWN_NAME
    json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(data), encoding="utf-8")
    return json_path, markdown_path


def print_summary(metrics: SpikeMetrics, report: SpikeReport) -> None:
    print()
    print("Summary")
    print(f"  scenario runs:          {metrics.cases_run} (API calls {metrics.calls_made})")
    print(f"  JSON valid, first:      {_pct(metrics.json_valid_first_rate)}")
    print(f"  schema valid, first:    {_pct(metrics.schema_valid_first_rate)}")
    print(f"  schema valid, final:    {_pct(metrics.schema_valid_final_rate)}")
    print(f"  decision correct:       {_pct(metrics.action_correct_rate)}")
    print(f"  repairs / errors:       {_pct(metrics.repair_rate)} / {_pct(metrics.error_rate)}")
    print(f"  avg tokens (reasoning): {metrics.avg_total_tokens:.0f} ({metrics.avg_reasoning_tokens:.0f})")
    print(f"  latency avg / p95:      {_secs(metrics.avg_latency_seconds)} / {_secs(metrics.p95_latency_seconds)}")
    print(f"  billed cost:            ${metrics.total_billed_cost_usd:.6f}")
    print(f"  recommended max_tokens: {metrics.recommended_max_tokens}")
    if report.stopped_early:
        print(f"  stopped early:          {report.stopped_early}")


# ---------- entry point ----------

def main(
    argv: Sequence[str] | None = None,
    *,
    config_loader: Callable[[], LLMConfig] = load_config,
    gateway_factory: Callable[..., LLMGateway] = LLMGateway,
    ask: Callable[[str], str] = input,
) -> int:
    """Run the spike. Returns 0 on completion, 2 if cancelled or misconfigured."""
    args = parse_args(argv)
    try:
        cases = select_cases(args.cases)
    except ValueError as exc:
        print(f"Error: {exc}")
        return 2

    config = config_loader()
    if args.mode:
        config = config.model_copy(update={"mode": args.mode})
    budget = SpikeBudget(max_calls=args.max_calls, max_cost_usd=args.max_cost)
    planned = len(cases) * args.runs
    output_dir = Path(args.output_dir)

    print(f"WP1 model spike | model {config.model} | mode {config.mode} | "
          f"{len(cases)} scenarios x {args.runs} runs = {planned} | max_tokens {args.max_tokens}")

    if config.mode != "replay" and not args.yes:
        worst_case = min(planned * MAX_CALLS_PER_CASE, budget.max_calls)
        answer = ask(f"This makes up to {worst_case} paid API calls "
                     f"(hard cap ${budget.max_cost_usd:.2f}). Continue? [y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            print("Cancelled; no API calls were made.")
            return 2

    gateway = gateway_factory(
        config=config,
        cache_dir=output_dir / "cache",
        event_log=EventLog(output_dir / "events.jsonl"),
    )

    progress = {"count": 0}

    def show(outcome: CaseOutcome) -> None:
        progress["count"] += 1
        print(format_outcome(progress["count"], planned, outcome))

    report = run_spike(gateway, cases, runs=args.runs, budget=budget,
                       max_tokens=args.max_tokens, on_outcome=show)
    metrics = compute_metrics(report.outcomes)
    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": config.model,
        "mode": config.mode,
        "runs": args.runs,
        "cases": [case.id for case in cases],
        "max_tokens": args.max_tokens,
        "budget": budget.model_dump(),
    }
    data = build_report_data(meta, report, metrics, per_case_summary(report.outcomes, cases))
    json_path, markdown_path = write_reports(data, output_dir)

    print_summary(metrics, report)
    print(f"\nSaved: {json_path}\nSaved: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())