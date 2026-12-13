"""Test execution requests from chat and from the Tester, and result digests for agents and chat.

The runner executes generated code with a clean environment, a temporary copy and timeouts, but not inside an
operating-system sandbox. So neither the Tester nor a chat message ever starts a run by itself:
request_test_run()   records a "test_run_requested" decision (who asked and why). One request is pending at a
                     time; it is fulfilled by the next run (tests_run) or dismissed by the developer.
                     The interface shows it with Run tests now / Dismiss; only the developer's click executes,
                     through the existing run_tests() (gate, run lock, isolation, fingerprint, freshness).
run_tests_tool()     the Tester's run_tests tool: never executes. It returns the latest results per test and per
                     requirement when they are current, and otherwise files a request for the developer.
results_digest() / results_markdown()  the same results for an agent observation and for the chat.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.test_run import (
    TESTS_RUN,
    TestRun,
    TestRunError,
    failure_line,
    latest_run,
    planned_tests,
    run_freshness,
)
from finagent.tools.registry import Tool

TEST_RUN_REQUESTED = "test_run_requested"
TEST_RUN_DISMISSED = "test_run_request_dismissed"
MAX_REASON_CHARS = 300
MAX_DIGEST_FAILURES = 10


class TestRunRequest(BaseModel):
    """A pending request to run the tests; only the developer starts the run."""

    __test__ = False

    requested_by: str                  # "tester" or "developer" (chat)
    reason: str
    requested_at: str


def pending_test_run(workspace: Workspace) -> TestRunRequest | None:
    """The request not yet fulfilled by a run or dismissed, if any (read from the activity log in order)."""
    pending = None
    for event in ActivityLog(workspace.events_path).read():
        if event.event != "decision" or event.artifact != "tests":
            continue
        if event.action == TEST_RUN_REQUESTED:
            pending = TestRunRequest(requested_by=event.agent, reason=event.why or "", requested_at=event.timestamp)
        elif event.action in (TESTS_RUN, TEST_RUN_DISMISSED):
            pending = None
    return pending


def request_test_run(workspace: Workspace, requested_by: str, reason: str = "",
                     activity_log: ActivityLog | None = None) -> TestRunRequest:
    """Ask the developer to run the tests. Never executes anything; a pending request is reused."""
    plan = planned_tests(workspace)
    if plan.blocked:
        raise TestRunError(plan.blocked)
    pending = pending_test_run(workspace)
    if pending is not None:
        return pending
    activity_log = activity_log or ActivityLog(workspace.events_path)
    text = (reason or "").strip()[:MAX_REASON_CHARS] or "Run the tests against the approved code."
    event = activity_log.record(event="decision", agent=requested_by, action=TEST_RUN_REQUESTED, artifact="tests",
                                version=plan.tests_version, why=text, status="pending")
    return TestRunRequest(requested_by=requested_by, reason=text, requested_at=event.timestamp)


def dismiss_test_run(workspace: Workspace, activity_log: ActivityLog | None = None) -> None:
    if pending_test_run(workspace) is None:
        raise TestRunError("there is no test run request to dismiss")
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="developer", action=TEST_RUN_DISMISSED, artifact="tests")


# ---------- results for agents and chat ----------

def results_digest(workspace: Workspace, run: TestRun) -> dict:
    """The run per test and per requirement, compact enough for an agent observation."""
    outdated = run_freshness(workspace, run)
    return {
        "run": run.id, "status": run.status, "summary": run.summary(), "current": outdated is None,
        "outdated_because": outdated, "tests": f"{run.source} tests v{run.tests_version}",
        "code_version": run.code_version,
        "failures": [{"test": c.nodeid, "outcome": c.outcome, "requirements": c.requirements,
                      "error": failure_line(c), **({"not_collected": True} if c.collection_error else {})}
                     for c in run.failures[:MAX_DIGEST_FAILURES]],
        "more_failures": max(0, len(run.failures) - MAX_DIGEST_FAILURES),
        "requirements": {r.id: r.status for r in run.requirements},
    }


def results_markdown(workspace: Workspace, run: TestRun) -> str:
    """The run for the chat: summary, failures and requirement coverage."""
    digest = results_digest(workspace, run)
    lines = [f"**{run.id}** ({digest['tests']}, code v{run.code_version}): {run.summary()}"]
    if run.error:
        lines.append(f"Problem: {run.error}")
    for failure in digest["failures"]:
        reqs = f" [{', '.join(failure['requirements'])}]" if failure["requirements"] else ""
        if failure.get("not_collected"):
            lines.append(f"- NOT COLLECTED `{failure['test']}`{reqs} (none of its tests ran): {failure['error']}")
        else:
            lines.append(f"- {failure['outcome'].upper()} `{failure['test']}`{reqs}: {failure['error']}")
    if digest["more_failures"]:
        lines.append(f"- ... and {digest['more_failures']} more (see P5 Testing)")
    counts = {status: sum(1 for s in digest["requirements"].values() if s == status)
              for status in ("passed", "failed", "untested")}
    lines.append(f"Requirements: {counts['passed']} passed, {counts['failed']} failed, {counts['untested']} without a test"
                 + (f" ({', '.join(r for r, s in digest['requirements'].items() if s == 'untested')})"
                    if counts["untested"] else "") + ".")
    if not digest["current"]:
        lines.append(f"These results are outdated: {digest['outdated_because']}.")
    return "\n".join(lines)


# ---------- the Tester's run_tests tool ----------

class RunTestsArgs(BaseModel):
    reason: str = Field(default="", max_length=MAX_REASON_CHARS, description="Why the tests should run")


def run_tests_tool(workspace: Workspace, activity_log: ActivityLog | None = None) -> Tool:
    """run_tests for the Tester: current results, or a request for the developer. It never executes code."""

    def run_tests_or_request(args: RunTestsArgs) -> dict:
        run = latest_run(workspace)
        output: dict = {"executed": False, "latest_run": results_digest(workspace, run) if run else None}
        if run is not None and run_freshness(workspace, run) is None:
            output["note"] = "The latest results are current for the approved code and these tests."
            return output
        plan = planned_tests(workspace)
        if plan.blocked:
            output["note"] = f"The tests cannot run now: {plan.blocked}"
            return output
        request_test_run(workspace, "tester", args.reason, activity_log)
        output["note"] = ("No current results. A test run was requested: generated code runs only when the "
                          "developer starts it, so continue without new results.")
        return output

    return Tool(name="run_tests", args_model=RunTestsArgs, function=run_tests_or_request,
                description="request a test run (the developer starts it) and return the latest results per test "
                            "and per requirement")
