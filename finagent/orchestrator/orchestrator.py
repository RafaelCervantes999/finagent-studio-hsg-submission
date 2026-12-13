"""Orchestrator: turns developer actions into the phase workflow (blueprint section 05).

run_phase(artifact)          phase gate -> context pack -> agent run -> proposal staged -> IN_REVIEW
approve(artifact)            apply the staged proposal -> APPROVED -> git baseline -> handoff
reject(artifact)             -> DRAFT; a whole-phase proposal is discarded, an assembled code proposal is kept
handle_message(text)         intent router -> the matching action ("run the tests" files a request; the
                             developer confirms it in the interface before any generated code runs)
plan_change(request)         Change Coordinator -> ChangePlan stored in changes.jsonl
approve_change / reject_change / run_next_change_task   the P7 change cycle
Decisions, routes and handoffs go to the activity log in events.jsonl. The orchestrator
never calls the LLM for agent work itself; agents do, through the AgentRunner.
Only one run per phase and workspace runs at a time (see run_lock.py).
A code proposal assembled from individually accepted modules (code_assembly.py) is recognised by its
persisted "code_proposal_submitted" decision for the version in review. Rejecting it returns code to DRAFT
and keeps every staged, accepted module; re-running the whole code phase over it is refused.
"""
from __future__ import annotations

import re
import shutil
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.agents.definitions import agent_spec
from finagent.agents.results import ChangePlan, ChangeTask, CodeProposal, DesignProposal, TestProposal
from finagent.agents.runner import AgentRunner
from finagent.artifacts.baseline import BaselineStore, approve_and_baseline
from finagent.artifacts.design_rationale import DESIGN_RATIONALE, rationale_markdown
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.messages import HandoffMessage
from finagent.artifacts.requirements import REQ_ID_PATTERN, RequirementsDocument
from finagent.artifacts.workspace import Workspace, WorkspaceError, atomic_write_text
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.changes import ChangeLog, ChangeRecord
from finagent.orchestrator.context import REJECTED_TESTS_DIR, ContextBuilder, ContextPack
from finagent.orchestrator.router import IntentRouter, Route, declines_test_run
from finagent.orchestrator.run_lock import RunLocked, run_lock

PHASES: dict[str, tuple[str, str | None]] = {
    "requirements": ("requirements_analyst", None),
    "design": ("designer", None),
    "code": ("developer", None),
    "tests": ("tester", "generate"),
}
STAGED_PREFIXES: dict[str, tuple[str, ...]] = {
    "requirements": ("requirements.json", "requirements.md"),
    "design": ("design/",),
    "code": ("src/",),            # deploy/ belongs to the deployment artifact (P6)
    "tests": ("tests/",),
    "deployment": ("deploy/",),
}
NEXT_AGENT = {"requirements": "designer", "design": "developer", "code": "tester"}
# What an approved artifact cannot be without (a file, or a folder holding at least one file): staged by the proposal
# or, for a version kept unchanged, already in place. Audit, December 2026: a proposal whose staged files had vanished
# (an interrupted run) was approved and reported as approved although requirements.json did not exist.
ESSENTIAL_CONTENT = {"requirements": "requirements.json", "design": "design/model.json", "code": "src/",
                     "tests": "tests/", "deployment": "deploy/"}
CODE_PROPOSAL_SUBMITTED = "code_proposal_submitted"   # decision recorded by code_assembly.submit_code_proposal
SUBMISSION_EVENTS = ("submit_for_review", CODE_PROPOSAL_SUBMITTED, "reject", "approve")
MODULES_KEPT = "modules_kept"   # status of the rejection of an assembled code proposal
DEFAULT_TASKS = {
    "requirements": "Turn the developer's idea into requirements, asking clarifying questions where needed.",
    "design": "Create or update the UML design for the approved requirements.",
    "code": "Generate every module listed under 'Modules to generate'.",
    "tests": "Write tests for the requirements in the context.",
}


class OrchestratorError(RuntimeError):
    """Raised for actions that do not fit the current workflow state."""


class PhaseOutcome(BaseModel):
    """What happened when a phase ran (or was rejected)."""

    artifact: str
    status: Literal["in_review", "needs_input", "failed", "draft"]
    version: int
    run_id: str | None = None
    steps: int = 0
    questions: list[str] = Field(default_factory=list)
    staged: list[str] = Field(default_factory=list)
    error: str | None = None
    total_tokens: int = 0
    kept: str | None = None   # after a failed run: what was restored (the approved version or the pending proposal)


class ApprovalOutcome(BaseModel):
    """What happened when an artifact was approved."""

    artifact: str
    version: int
    baseline: int | None = None
    applied: list[str] = Field(default_factory=list)
    made_stale: list[str] = Field(default_factory=list)
    retired: list[str] = Field(default_factory=list)   # obsolete code modules removed with this approval
    handoff: HandoffMessage | None = None


class ChangeOutcome(BaseModel):
    """What happened when the Change Coordinator planned a change."""

    change_id: str
    status: Literal["planned", "needs_input", "failed"]
    plan: ChangePlan | None = None
    questions: list[str] = Field(default_factory=list)
    error: str | None = None
    run_id: str | None = None


class ChatOutcome(BaseModel):
    """What happened with one chat message."""

    route: Route
    phase: PhaseOutcome | None = None
    change: ChangeOutcome | None = None
    note: str | None = None


class Orchestrator:
    """Runs phases, applies decisions, routes chat and manages changes for one workspace."""

    def __init__(
        self,
        workspace: Workspace,
        runner: AgentRunner,
        baselines: BaselineStore | None = None,
        activity_log: ActivityLog | None = None,
        context_builder: ContextBuilder | None = None,
        router: IntentRouter | None = None,
        changes: ChangeLog | None = None,
    ) -> None:
        self.workspace = workspace
        self.runner = runner
        self.baselines = baselines
        self.activity_log = activity_log or ActivityLog(workspace.events_path)
        self.context = context_builder or ContextBuilder(workspace)
        self.router = router or IntentRouter()  # keyword routing unless a gateway is given
        self.changes = changes or ChangeLog(workspace.changes_path)

    # ---------- queries ----------

    def status(self) -> dict[str, str]:
        return self.workspace.load_manifest().summary()

    def assembled_proposal_in_review(self) -> bool:
        """True when the code in review was assembled from accepted modules (not a whole-phase run).

        Decided from the persisted decision log: the latest submission, rejection or approval of code
        must be a "code_proposal_submitted" decision for the version that is in review now.
        """
        record = self.workspace.load_manifest().artifacts.get("code")
        if record is None or record.state != ArtifactState.IN_REVIEW:
            return False
        for event in reversed(self.activity_log.read()):
            if event.event == "decision" and event.artifact == "code" and event.action in SUBMISSION_EVENTS:
                return event.action == CODE_PROPOSAL_SUBMITTED and event.version == record.version
        return False

    def staged_for(self, artifact: str) -> list[str]:
        prefixes = STAGED_PREFIXES[artifact]
        return [p for p in self.workspace.staged_files()
                if any(p == prefix or (prefix.endswith("/") and p.startswith(prefix)) for prefix in prefixes)]

    # ---------- phases ----------

    def run_phase(
        self,
        artifact: str,
        instruction: str | None = None,
        *,
        answers: list[str] | None = None,
        comment: str | None = None,
        modules: list[str] | None = None,
        requirement_ids: list[str] | None = None,
    ) -> PhaseOutcome:
        """Draft -> agent run -> staged proposal -> IN_REVIEW (or questions / failure).

        Only one run per phase and workspace at a time: an overlapping request (for example a
        second click while the model is still answering) is refused with a clear message instead
        of corrupting the first run's outcome. Retrying after a finished, failed run is allowed.
        """
        if artifact not in PHASES:
            raise OrchestratorError(f"phase '{artifact}' is not supported yet; supported: {', '.join(PHASES)}")
        try:
            with run_lock(self.workspace.root, artifact):
                return self._run_phase(artifact, instruction, answers=answers, comment=comment,
                                       modules=modules, requirement_ids=requirement_ids)
        except RunLocked as exc:
            raise OrchestratorError(str(exc)) from exc

    def _run_phase(
        self,
        artifact: str,
        instruction: str | None,
        *,
        answers: list[str] | None,
        comment: str | None,
        modules: list[str] | None,
        requirement_ids: list[str] | None,
    ) -> PhaseOutcome:
        agent, task = PHASES[artifact]
        if artifact == "code" and self.assembled_proposal_in_review():
            raise OrchestratorError("the code in review was assembled from accepted modules; reject it to revise "
                                    "individual modules instead of re-running the whole code phase")
        if artifact == "requirements":
            from finagent.orchestrator.requirement_fixes import run_phase_block as correction_block  # imports this
            blocked = correction_block(self.workspace)
            if blocked:
                raise OrchestratorError(f"cannot run the whole Requirements Analyst: {blocked}")
        if artifact == "tests":
            from finagent.orchestrator.test_revision import run_phase_block  # imports this module
            blocked = run_phase_block(self.workspace)
            if blocked:
                raise OrchestratorError(f"cannot run the whole Tester: {blocked}")

        manifest = self.workspace.load_manifest()
        state = manifest.state_of(artifact)
        record = manifest.artifacts.get(artifact)
        # A failed run must not lose what existed: an approved or stale version comes back as it was, and a
        # pending proposal comes back in review. A first draft (or a retry after FAILED) still ends FAILED.
        previous = ((state, record.version, dict(record.based_on))
                    if record is not None and state in (ArtifactState.APPROVED, ArtifactState.STALE,
                                                        ArtifactState.IN_REVIEW) else None)
        pending: dict[str, str] = {}
        if state == ArtifactState.IN_REVIEW:  # re-running replaces the pending proposal once a new one exists
            pending = {p: (self.workspace.staging_dir / p).read_text(encoding="utf-8")
                       for p in self.staged_for(artifact)}
            self.workspace.discard_staged(self.staged_for(artifact))
            manifest.reject(artifact)
        elif state == ArtifactState.DRAFT:  # continuing after questions or a rejection
            blocking = manifest.blocking_inputs(artifact)
            if blocking:
                raise OrchestratorError(f"cannot run {artifact}: input(s) not approved: {', '.join(blocking)}")
        else:
            manifest.start_draft(artifact)  # FAILED -> DRAFT is the retry; raises GateClosed if inputs are not approved
        self.workspace.save_manifest(manifest)
        version = manifest.artifacts[artifact].version

        if artifact == "tests" and requirement_ids is None:     # a large suite is written in batches
            plan = self._test_batch_plan()
            if len(plan) > 1:
                return self._run_test_batches(plan, instruction, version, previous, pending)

        try:
            pack = self._context(artifact, answers=answers, comment=comment, modules=modules,
                                 requirement_ids=requirement_ids)
            run = self.runner.run(agent_spec(agent, task), instruction or DEFAULT_TASKS[artifact],
                                  context=pack.render() or None)
        except Exception as exc:                  # unexpected: put everything back, then report it
            self._restore(artifact, previous, pending, f"{type(exc).__name__}: {exc}")
            raise
        base = {"artifact": artifact, "version": version, "run_id": run.run_id,
                "steps": len(run.steps), "total_tokens": run.usage.total_tokens}

        if run.status == "ask_user":
            return PhaseOutcome(status="needs_input", questions=run.questions, **base)
        if run.status == "failed":
            kept = self._fail_or_restore(artifact, previous, pending, run.error or "agent run failed")
            return PhaseOutcome(status="failed", error=run.error, kept=kept, **base)

        try:
            staged = self._stage_result(artifact, run.result or {}, version)
        except (ValidationError, WorkspaceError) as exc:
            error = f"could not store the result: {exc}"
            self.workspace.discard_staged(self.staged_for(artifact))     # never a half-stored proposal
            kept = self._fail_or_restore(artifact, previous, pending, error)
            return PhaseOutcome(status="failed", error=error, kept=kept, **base)

        manifest = self.workspace.load_manifest()
        manifest.submit_for_review(artifact)
        self.workspace.save_manifest(manifest)
        self.activity_log.record(event="decision", agent="orchestrator", action="submit_for_review",
                                 artifact=artifact, version=version, run_id=run.run_id,
                                 observation=", ".join(staged))
        return PhaseOutcome(status="in_review", staged=staged, **base)

    def missing_content(self, artifact: str) -> str | None:
        """The essential file or folder the artifact would be approved without, or None."""
        essential = ESSENTIAL_CONTENT.get(artifact)
        if essential is None:
            return None
        for base in (self.workspace.staging_dir, self.workspace.root):
            target = base / essential
            if essential.endswith("/") and target.is_dir() and any(p.is_file() for p in target.rglob("*")
                                                                  if "__pycache__" not in p.parts):
                return None
            if not essential.endswith("/") and target.is_file():
                return None
        return essential

    def approve(self, artifact: str, confirmed_scope: bool = False) -> ApprovalOutcome:
        """Apply the staged proposal, approve, commit a baseline and hand over to the next agent.

        A design proposed for a corrected requirement that also changes unrelated elements is approved only with
        `confirmed_scope` (the developer confirmed those changes); the confirmation is recorded."""
        manifest = self.workspace.load_manifest()
        if manifest.state_of(artifact) != ArtifactState.IN_REVIEW:
            raise OrchestratorError(f"{artifact} is not waiting for review")
        if artifact == "design":
            from finagent.orchestrator.requirement_fixes import design_approval_block  # imports this module
            block = design_approval_block(self.workspace)
            if block is not None and not confirmed_scope:
                requirement, unrelated = block
                raise OrchestratorError(f"the design update also changes elements that do not trace {requirement}: "
                                        f"{'; '.join(unrelated)}. Confirm these changes before approving, or reject "
                                        "the proposal")
            if block is not None:
                self.activity_log.record(event="decision", agent="developer", action="design_scope_confirmed",
                                         artifact="design", version=manifest.artifacts["design"].version,
                                         refs=[block[0]], message="; ".join(block[1])[:4000],
                                         why="The developer confirmed the changes outside the corrected requirement")
        if artifact in ("requirements", "design", "tests"):
            from finagent.orchestrator.maintenance import scope_problems   # imports this module
            outside = scope_problems(self.workspace, artifact)
            if outside is not None and not confirmed_scope:
                request_id, changes = outside
                raise OrchestratorError(f"this {artifact} proposal also changes what maintenance request {request_id} "
                                        f"does not cover: {'; '.join(changes)}. Confirm these changes before "
                                        "approving, or reject the proposal")
            if outside is not None:
                self.activity_log.record(event="decision", agent="developer", action="maintenance_scope_confirmed",
                                         artifact=artifact, version=manifest.artifacts[artifact].version,
                                         refs=[outside[0]], message="; ".join(outside[1])[:4000],
                                         why="The developer confirmed changes outside the maintenance request")
        if artifact == "deployment":
            from finagent.orchestrator.deployment import approval_block  # imports this module
            block = approval_block(self.workspace)
            if block is not None:
                raise OrchestratorError(f"the deployment cannot be approved yet: {block}")
        if artifact == "tests":
            from finagent.orchestrator.test_run import approval_block as tests_approval_block  # imports this module
            block = tests_approval_block(self.workspace)
            if block is not None:
                raise OrchestratorError(f"the tests cannot be approved yet: {block}")
        missing = self.missing_content(artifact)
        if missing:
            raise OrchestratorError(f"the {artifact} under review has no {missing}: the proposal's files are missing "
                                    "(an interrupted run or a cleared staging folder). Nothing was approved; reject it "
                                    "and run the phase again")
        applied = list(self.workspace.apply_staged(self.staged_for(artifact)))
        if artifact == "deployment":
            from finagent.orchestrator.deployment import RUN_SH
            if (self.workspace.root / RUN_SH).is_file():
                (self.workspace.root / RUN_SH).chmod(0o755)       # runs as ./deploy/run.sh too
        retired: list[str] = []
        if artifact == "code":
            from finagent.orchestrator.module_generation import apply_retirements  # imports this module
            retired = apply_retirements(self.workspace, self.activity_log)   # obsolete modules leave with this version

        if self.baselines is not None:
            baseline, made_stale = approve_and_baseline(self.workspace, self.baselines, artifact)
            number: int | None = baseline.number
        else:
            manifest = self.workspace.load_manifest()
            made_stale = manifest.approve(artifact)
            self.workspace.save_manifest(manifest)
            number = None

        version = self.workspace.load_manifest().artifacts[artifact].version
        handoff = self._handoff(artifact, version, number, applied)
        self.activity_log.record(event="decision", agent="orchestrator", action="approve", artifact=artifact,
                                 version=version, baseline=number,
                                 observation="; ".join(
                                     ([f"stale: {', '.join(made_stale)}"] if made_stale else [])
                                     + ([f"retired: {', '.join(retired)}"] if retired else [])) or None)
        if handoff is not None:
            self.activity_log.record(event="handoff", agent=handoff.sender, recipient=handoff.recipient,
                                     intent=handoff.intent, refs=handoff.refs, why=handoff.reason,
                                     artifact=artifact, version=version, baseline=number)
        return ApprovalOutcome(artifact=artifact, version=version, baseline=number, applied=applied,
                               made_stale=made_stale, retired=retired, handoff=handoff)

    def reject(self, artifact: str, comment: str | None = None) -> PhaseOutcome:
        """Return to DRAFT. A whole-phase proposal is discarded; an assembled code proposal is kept.

        For code assembled from accepted modules, every staged module stays exactly as accepted (so its
        acceptance and SHA-256 stay valid) and can be revised and resubmitted individually.
        """
        manifest = self.workspace.load_manifest()
        if manifest.state_of(artifact) != ArtifactState.IN_REVIEW:
            raise OrchestratorError(f"{artifact} is not waiting for review")
        assembled = artifact == "code" and self.assembled_proposal_in_review()
        kept = self.staged_for(artifact) if assembled else []
        if artifact == "tests":
            self._keep_rejected_tests(self.staged_for(artifact))   # the next Tester run revises it (context.py)
        if not assembled:
            self.workspace.discard_staged(self.staged_for(artifact))
        record = manifest.reject(artifact)
        self.workspace.save_manifest(manifest)
        self.activity_log.record(event="decision", agent="orchestrator", action="reject",
                                 artifact=artifact, version=record.version, observation=comment,
                                 status=MODULES_KEPT if assembled else None)
        return PhaseOutcome(artifact=artifact, status="draft", version=record.version, staged=kept)

    def _keep_rejected_tests(self, staged: list[str]) -> None:
        folder = self.workspace.root / REJECTED_TESTS_DIR
        if folder.is_dir():
            shutil.rmtree(folder)
        for path in staged:
            source = self.workspace.staging_dir / path
            if source.is_file() and not source.is_symlink():
                atomic_write_text(folder / path, source.read_text(encoding="utf-8"))

    # ---------- chat ----------

    def handle_message(self, message: str, current_phase: str | None = None,
                       awaiting_answers: bool = False) -> ChatOutcome:
        """Route a chat message and perform the matching action."""
        from finagent.orchestrator.maintenance import chat_topic, maintainable, maintenance_chat  # imports this module

        topic = None if awaiting_answers else chat_topic(message, current_phase, maintainable(self.workspace))
        if topic is not None and not (current_phase == "deployment" and topic == "request"):
            route = Route(intent="maintenance", agent="change_coordinator", source="keywords",
                          reason=f"a maintenance {topic} message (answered from the P7 records)")
            self.activity_log.record(event="decision", agent="router", action="route:maintenance",
                                     recipient=route.agent, why=route.reason, status=route.source)
            return ChatOutcome(route=route, note=maintenance_chat(self.workspace, self, message, topic))
        route = self.router.route(message, current_phase=current_phase, awaiting_answers=awaiting_answers)
        self.activity_log.record(event="decision", agent="router", action=f"route:{route.intent}",
                                 recipient=route.agent, why=route.reason, status=route.source)
        if route.intent == "answer_questions":
            if current_phase not in PHASES:
                return ChatOutcome(route=route, note="No phase is waiting for answers.")
            return ChatOutcome(route=route, phase=self.run_phase(current_phase, answers=[message]))
        if route.intent == "edit_requirements":
            return ChatOutcome(route=route, phase=self.run_phase("requirements", answers=[message]))
        if route.intent == "refine_design":
            return ChatOutcome(route=route, phase=self.run_phase("design", comment=message))
        if route.intent == "change_request":
            return ChatOutcome(route=route, change=self.plan_change(message))
        if route.intent == "run_tests":
            return ChatOutcome(route=route, note=self._request_test_run(message))
        if route.intent == "deployment" or (current_phase == "deployment" and route.intent == "other"):
            from finagent.orchestrator.publishing import deployment_chat   # imports this module
            return ChatOutcome(route=route, note=deployment_chat(self.workspace, message, self.activity_log))
        if route.intent == "explain_design":           # read-only, from the saved design: no model call
            from finagent.orchestrator.design_explain import explain_design
            return ChatOutcome(route=route, note=explain_design(self.workspace, message,
                                                                activity_log=self.activity_log))
        if declines_test_run(message):
            return ChatOutcome(route=route, note=self._declined_test_run())
        return ChatOutcome(route=route, note="No action taken. Please rephrase, or use the phase buttons.")

    def _declined_test_run(self) -> str:
        from finagent.orchestrator.test_requests import pending_test_run   # imports this module

        note = "Understood: no test run was requested. The tests run only when you click Run tests now."
        if pending_test_run(self.workspace) is not None:
            note += " A run requested earlier is still waiting; dismiss it if you no longer want it."
        return note

    def _request_test_run(self, message: str) -> str:
        """A chat request to run the tests becomes a pending request; only the developer's click executes it."""
        from finagent.orchestrator.test_requests import request_test_run   # imports this module
        from finagent.orchestrator.test_run import TestRunError, planned_tests

        if declines_test_run(message):          # "don't run the tests" never files a request, whatever the route
            return self._declined_test_run()
        try:
            request_test_run(self.workspace, "developer", message, self.activity_log)
        except TestRunError as exc:
            return f"The tests cannot run now: {exc}"
        plan = planned_tests(self.workspace)
        what = "proposed" if plan.source == "proposal" else "approved"
        return (f"Ready to run the {what} tests v{plan.tests_version} ({len(plan.files)} file(s)) against the "
                f"approved code v{plan.code_version}. Generated code runs only when you confirm: click Run tests "
                "now (here or in P5 Testing).")

    # ---------- change requests (P7) ----------

    def plan_change(self, request: str) -> ChangeOutcome:
        """Ask the Change Coordinator for a plan and store it in changes.jsonl."""
        pack = self.context.for_coordinator(change_request=request)
        run = self.runner.run(agent_spec("change_coordinator"), "Plan this change request.",
                              context=pack.render())
        if run.status == "ask_user":
            record = self.changes.save(ChangeRecord(request=request, status="needs_input",
                                                    note="; ".join(run.questions)))
            return ChangeOutcome(change_id=record.id, status="needs_input", questions=run.questions,
                                 run_id=run.run_id)
        if run.status == "failed":
            record = self.changes.save(ChangeRecord(request=request, status="failed", note=run.error))
            return ChangeOutcome(change_id=record.id, status="failed", error=run.error, run_id=run.run_id)

        plan = ChangePlan.model_validate(run.result)
        record = self.changes.save(ChangeRecord(request=request, status="planned", plan=plan))
        self.activity_log.record(event="decision", agent="orchestrator", action="plan_change",
                                 run_id=run.run_id, observation=plan.summary,
                                 refs=[t.agent for t in plan.tasks] or None)
        return ChangeOutcome(change_id=record.id, status="planned", plan=plan, run_id=run.run_id)

    def approve_change(self, change_id: str) -> ChangeRecord:
        record = self._change(change_id)
        if record.status != "planned":
            raise OrchestratorError(f"change {change_id} is {record.status}, not planned")
        self.activity_log.record(event="decision", agent="orchestrator", action="approve_change",
                                 observation=change_id)
        return self.changes.save(record.model_copy(update={"status": "approved"}))

    def reject_change(self, change_id: str, comment: str | None = None) -> ChangeRecord:
        record = self._change(change_id)
        if record.status != "planned":
            raise OrchestratorError(f"change {change_id} is {record.status}, not planned")
        self.activity_log.record(event="decision", agent="orchestrator", action="reject_change",
                                 observation=comment or change_id)
        return self.changes.save(record.model_copy(update={"status": "rejected", "note": comment}))

    def run_next_change_task(self, change_id: str) -> PhaseOutcome:
        """Run the phase of the plan's next task; the phase gate enforces dependency order."""
        record = self._change(change_id)
        if record.status != "approved" or record.plan is None:
            raise OrchestratorError(f"change {change_id} is {record.status}; only approved plans can run")
        task = record.plan.tasks[record.next_task]
        outcome = self._run_task(task, record.request)
        if outcome.status == "in_review":
            next_task = record.next_task + 1
            status = "done" if next_task == len(record.plan.tasks) else "approved"
            self.changes.save(record.model_copy(update={"next_task": next_task, "status": status}))
        return outcome

    # ---------- helpers ----------

    def _change(self, change_id: str) -> ChangeRecord:
        try:
            return self.changes.get(change_id)
        except KeyError as exc:
            raise OrchestratorError(str(exc)) from exc

    def _run_task(self, task: ChangeTask, request: str) -> PhaseOutcome:
        if task.agent == "requirements_analyst":
            return self.run_phase("requirements", task.instruction, answers=[request])
        if task.agent == "designer":
            return self.run_phase("design", task.instruction, comment=request)
        if task.agent == "developer":
            modules = [r for r in task.refs if r.startswith("CLS-") or r.startswith("src/")] or None
            return self.run_phase("code", task.instruction, modules=modules)
        requirement_ids = [r for r in task.refs if re.match(REQ_ID_PATTERN, r)] or None
        return self.run_phase("tests", task.instruction, requirement_ids=requirement_ids)

    def _context(self, artifact: str, **kwargs: Any) -> ContextPack:
        if artifact == "requirements":
            return self.context.for_analyst(answers=kwargs["answers"])
        if artifact == "design":
            return self.context.for_designer(comment=kwargs["comment"])
        if artifact == "code":
            return self.context.for_developer(modules=kwargs["modules"])
        return self.context.for_tester(requirement_ids=kwargs["requirement_ids"])

    def _stage_result(self, artifact: str, result: dict[str, Any], version: int) -> list[str]:
        """Stage the agent's result as files; nothing reaches the workspace before approval."""
        if artifact == "requirements":
            document = RequirementsDocument.model_validate(result).model_copy(update={"version": version})
            return [
                self.workspace.stage("requirements.json", document.model_dump_json(indent=2) + "\n"),
                self.workspace.stage("requirements.md", document.to_markdown()),
            ]
        if artifact == "design":
            proposal = DesignProposal.model_validate(result)
            model = proposal.model.model_copy(update={"version": version})
            staged = [self.workspace.stage("design/model.json", model.to_json() + "\n")]
            staged += [self.workspace.stage(f.path, f.content) for f in proposal.behavior_files]
            # The designer's explanation is reviewed, approved and baselined with the design it explains
            staged.append(self.workspace.stage(DESIGN_RATIONALE, rationale_markdown(version, proposal.rationale)))
            return staged
        schema = CodeProposal if artifact == "code" else TestProposal
        proposal = schema.model_validate(result)
        return [self.workspace.stage(f.path, f.content) for f in proposal.files]

    def _test_batch_plan(self) -> list:
        from finagent.orchestrator.test_batches import plan_batches
        document = self.workspace.load_requirements()
        return plan_batches(document, self.workspace.load_design()) if document is not None else []

    def _run_test_batches(self, plan: list, instruction: str | None, version: int, previous: tuple | None,
                          pending: dict[str, str]) -> PhaseOutcome:
        """The Tester once per batch (test_batches.py); completed batches are kept between runs, so a failed or
        truncated batch is retried alone; only the complete merged suite is staged for review."""
        from finagent.orchestrator import test_batches as tb

        progress = tb.load_progress(self.workspace, tb.fingerprint(self.workspace, plan, instruction or ""))
        base: dict[str, Any] = {"artifact": "tests", "version": version, "run_id": None, "steps": 0,
                                "total_tokens": 0}
        for index, batch in enumerate(plan, start=1):
            if batch.id in progress.done:
                continue
            note = tb.batch_note(batch, index, len(plan), progress.done)
            try:
                pack = self.context.for_tester(requirement_ids=batch.requirement_ids, batch_note=note,
                                               smoke=index == 1)
                run = self.runner.run(agent_spec("tester", "generate"), instruction or DEFAULT_TASKS["tests"],
                                      context=pack.render() or None)
            except Exception as exc:              # unexpected: put everything back (completed batches stay kept)
                self._restore("tests", previous, pending, f"{type(exc).__name__}: {exc}")
                raise
            base.update(run_id=run.run_id, steps=base["steps"] + len(run.steps),
                        total_tokens=base["total_tokens"] + run.usage.total_tokens)
            if run.status == "ask_user":
                return PhaseOutcome(status="needs_input", questions=run.questions, **base)
            problems = ([run.error or "agent run failed"] if run.status == "failed"
                        else tb.check_batch(batch, run.result or {}, progress.done))
            if problems:
                kept_batches = len(progress.done)
                error = (f"Batch {index} of {len(plan)} ({', '.join(batch.requirement_ids)}) failed: "
                         f"{'; '.join(problems)}. {kept_batches} completed batch"
                         f"{'' if kept_batches == 1 else 'es'} kept: run the phase again to continue from batch "
                         f"{index}; nothing was staged for review.")
                kept = self._fail_or_restore("tests", previous, pending, error)
                return PhaseOutcome(status="failed", error=error, kept=kept, **base)
            progress.done[batch.id] = {"files": run.result["files"], "covers": run.result["covers"]}
            tb.save_progress(self.workspace, progress)
            self.activity_log.record(event="decision", agent="orchestrator", action="test_batch_done",
                                     artifact="tests", version=version, run_id=run.run_id, refs=batch.requirement_ids,
                                     observation=f"batch {index} of {len(plan)}: "
                                                 + ", ".join(f["path"] for f in run.result["files"]))
        try:
            staged = self._stage_result("tests", tb.merge(plan, progress.done), version)
        except (ValidationError, WorkspaceError) as exc:
            error = f"could not store the merged test suite: {exc}"
            self.workspace.discard_staged(self.staged_for("tests"))
            kept = self._fail_or_restore("tests", previous, pending, error)
            return PhaseOutcome(status="failed", error=error, kept=kept, **base)
        tb.clear_progress(self.workspace)
        manifest = self.workspace.load_manifest()
        manifest.submit_for_review("tests")
        self.workspace.save_manifest(manifest)
        self.activity_log.record(event="decision", agent="orchestrator", action="submit_for_review",
                                 artifact="tests", version=version, run_id=base["run_id"],
                                 observation=f"{len(plan)} batches merged: " + ", ".join(staged))
        return PhaseOutcome(status="in_review", staged=staged, **base)

    def _fail_or_restore(self, artifact: str, previous: tuple | None, pending: dict[str, str],
                         reason: str) -> str | None:
        """After a failed run: restore what existed before it (see _run_phase), or record FAILED."""
        kept = self._restore(artifact, previous, pending, reason)
        if kept is None:
            self._fail(artifact, reason)
        return kept

    def _restore(self, artifact: str, previous: tuple | None, pending: dict[str, str], reason: str) -> str | None:
        """Put back the state, version and pending proposal that existed before a failed run. Returns what was
        kept, or None when there was nothing to restore (a first draft)."""
        manifest = self.workspace.load_manifest()
        if previous is None or manifest.state_of(artifact) != ArtifactState.DRAFT:
            return None
        state, version, based_on = previous
        self.workspace.discard_staged(self.staged_for(artifact))
        for path, content in pending.items():
            self.workspace.stage(path, content)
        record = manifest.withdraw_draft(artifact, state, version, based_on=based_on)
        self.workspace.save_manifest(manifest)
        kept = (f"the proposal of {artifact} v{record.version} is in review again, unchanged"
                if record.state == ArtifactState.IN_REVIEW else f"{artifact} v{record.version} is "
                f"{record.state.value} again, unchanged")
        self.activity_log.record(event="decision", agent="orchestrator", action="run_failed_restored",
                                 artifact=artifact, version=record.version, error=reason, observation=kept)
        return kept

    def _fail(self, artifact: str, reason: str) -> None:
        manifest = self.workspace.load_manifest()
        manifest.fail(artifact, reason)
        self.workspace.save_manifest(manifest)
        self.activity_log.record(event="decision", agent="orchestrator", action="fail",
                                 artifact=artifact, error=reason)

    def _handoff(self, artifact: str, version: int, baseline: int | None,
                 applied: list[str]) -> HandoffMessage | None:
        recipient = NEXT_AGENT.get(artifact)
        if recipient is None:
            return None
        refs = [artifact]
        if artifact == "requirements":
            document = self.workspace.load_requirements()
            refs += document.ids() if document else []
        elif artifact == "design":
            model = self.workspace.load_design()
            refs += [c.id for c in model.classes] if model else []
        else:
            refs += [path for path in applied if path.startswith("src/")]
        where = f" at baseline-{baseline}" if baseline is not None else ""
        return HandoffMessage(
            sender=PHASES[artifact][0], recipient=recipient, intent="artifact_ready", refs=refs,
            reason=f"{artifact} v{version} approved{where}",
            payload={"artifact": artifact, "version": version, "baseline": baseline},
        )
    