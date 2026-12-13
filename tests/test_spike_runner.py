"""End-to-end tests for the spike runner with fake clients. No network calls."""
import json
from types import SimpleNamespace

from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.llm.spike import CaseOutcome
from finagent.llm.spike_cases import SPIKE_CASES, cases_by_id
from finagent.llm.spike_runner import main, parse_args, per_case_summary, render_markdown

MODEL = "deepseek/deepseek-v4.1-flash-1017"
FAKE_KEY = "test-key-123-not-real"


def ideal_reply(case):
    if case.expected_action == "tool":
        return {"action": "tool", "tool": case.expected_tool, "args": {}}
    if case.expected_action == "ask_user":
        return {"action": "ask_user", "questions": ["Which currencies do your customers use?"]}
    result = {key: case.expected_result_values.get(key, ["placeholder"]) for key in case.required_result_keys}
    return {"action": "final", "result": result}


class CaseAwareClient:
    """Fake model that recognises the scenario from the user message and answers ideally."""

    def __init__(self):
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        user_text = next(m["content"] for m in reversed(kwargs["messages"]) if m["role"] == "user")
        case = next(c for c in SPIKE_CASES if user_text.startswith(c.user))
        choice = SimpleNamespace(message=SimpleNamespace(content=json.dumps(ideal_reply(case))),
                                 finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=400, completion_tokens=60, total_tokens=460,
                                completion_tokens_details=SimpleNamespace(reasoning_tokens=30),
                                cost=0.00002)
        return SimpleNamespace(choices=[choice], model=MODEL, usage=usage)


class ExplodingClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        raise AssertionError("replay must never call the API")


def run_main(tmp_path, args, client, answer="y"):
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return answer

    code = main(
        [*args, "--output-dir", str(tmp_path / "spike")],
        config_loader=lambda: LLMConfig(api_key=FAKE_KEY),
        gateway_factory=lambda **kwargs: LLMGateway(client=client, **kwargs),
        ask=ask,
    )
    return code, asked


def load_results(tmp_path):
    return json.loads((tmp_path / "spike" / "spike_results.json").read_text())


def test_default_arguments():
    args = parse_args([])
    assert (args.mode, args.runs, args.max_calls, args.max_cost, args.max_tokens) == (None, 2, 40, 0.05, 2048)


def test_record_run_writes_json_markdown_cache_and_events(tmp_path):
    code, _ = run_main(tmp_path, ["--mode", "record", "--runs", "1", "--yes"], CaseAwareClient())
    assert code == 0
    data = load_results(tmp_path)
    assert data["meta"]["mode"] == "record"
    assert len(data["outcomes"]) == 8
    assert data["metrics"]["action_correct_rate"] == 1.0
    markdown = (tmp_path / "spike" / "spike_results.md").read_text()
    assert "# WP1 model spike results" in markdown and "`ra_vague_idea`" in markdown
    assert len(list((tmp_path / "spike" / "cache").glob("*.json"))) == 8
    assert len((tmp_path / "spike" / "events.jsonl").read_text().splitlines()) == 8


def test_replay_reproduces_the_recorded_run_for_free(tmp_path):
    run_main(tmp_path, ["--mode", "record", "--runs", "1", "--yes"], CaseAwareClient())
    recorded = load_results(tmp_path)
    code, asked = run_main(tmp_path, ["--mode", "replay", "--runs", "1"], ExplodingClient())
    replayed = load_results(tmp_path)
    assert code == 0 and asked == []
    assert replayed["per_case"][0]["correct"] == recorded["per_case"][0]["correct"]
    assert replayed["metrics"]["action_correct_rate"] == 1.0
    assert replayed["metrics"]["total_billed_cost_usd"] == 0.0
    assert all(o["from_cache"] for o in replayed["outcomes"])
    assert "n/a" in (tmp_path / "spike" / "spike_results.md").read_text()  # no live latency


def test_paid_run_asks_first_and_can_be_cancelled(tmp_path):
    client = CaseAwareClient()
    code, asked = run_main(tmp_path, ["--mode", "record"], client, answer="n")
    assert code == 2
    assert "up to 32 paid API calls" in asked[0]  # 8 scenarios x 2 runs x 2 calls
    assert client.calls == []
    assert not (tmp_path / "spike").exists()


def test_unknown_scenario_id_is_rejected(tmp_path):
    client = CaseAwareClient()
    code, _ = run_main(tmp_path, ["--mode", "record", "--cases", "nope", "--yes"], client)
    assert code == 2 and client.calls == []


def test_scenario_subset(tmp_path):
    args = ["--mode", "record", "--runs", "1", "--yes", "--cases", "ra_vague_idea,coordinator_impact"]
    run_main(tmp_path, args, CaseAwareClient())
    data = load_results(tmp_path)
    assert data["meta"]["cases"] == ["ra_vague_idea", "coordinator_impact"]
    assert len(data["outcomes"]) == 2


def test_per_case_summary_counts_decisions_and_errors():
    case = cases_by_id()["ra_due_date_tool"]
    outcomes = [
        CaseOutcome(case_id=case.id, run=1, action_correct=True, schema_valid_first=True,
                    actual_action="tool", actual_tool="date_calc", attempts=1, total_tokens=400,
                    latency_seconds=1.0),
        CaseOutcome(case_id=case.id, run=2, attempts=2, total_tokens=600, latency_seconds=3.0,
                    error="No valid JSON"),
    ]
    (row,) = per_case_summary(outcomes, [case])
    assert (row["runs"], row["correct"], row["errors"]) == (2, 1, 1)
    assert row["actions_seen"] == {"tool:date_calc": 1, "error": 1}
    assert row["avg_total_tokens"] == 500
    assert row["avg_latency_seconds"] == 2.0


def test_markdown_lists_every_scenario(tmp_path):
    run_main(tmp_path, ["--mode", "record", "--runs", "1", "--yes"], CaseAwareClient())
    markdown = render_markdown(load_results(tmp_path))
    for case in SPIKE_CASES:
        assert f"`{case.id}`" in markdown
    assert "FINAGENT_MAX_TOKENS" in markdown
    