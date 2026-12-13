"""Scripted showcase scenarios, clicked through FinAgent Studio (app.py) exactly as a developer would.

A scenario is a list of steps (create a project, run P1 with an idea, approve, generate P4 module by module, run
the tests, prepare and approve the release, submit a P7 request, edit a file by hand, repair drift, complete the
request). Streamlit's AppTest drives the real widgets, so every gate, message and state transition is the one a
user meets. The same steps run in two modes:

  record   live model calls; every answer is stored in the workspace's llm_cache/; the outcome is saved
  replay   answers only from llm_cache/ (no key, no network); the outcome must equal the recorded one

The outcome of each scenario holds the baseline number, every artifact's state and version, the request statuses,
the last test run and a digest of every approved artifact file, so a replay proves that the same requirements,
design, code and tests were produced again from the recording.

Used by scripts/showcase.py (record, verify). Steps only use the interface; the hand edit writes a file in the
workspace, as an edit in an editor would.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Callable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
APP = str(PROJECT_ROOT / "app.py")
TIMEOUT = 1800                                  # seconds per interaction (a live module can take minutes)
DIGEST_PREFIXES = ("requirements.json", "requirements.md", "design/", "src/", "tests/", "deploy/")


class ScenarioError(RuntimeError):
    pass


class Studio:
    """One workspace in FinAgent Studio, driven through app.py."""

    def __init__(self, root: Path, slug: str, say: Callable[[str], None] = print,
                 between: Callable[[str], None] | None = None, review_code: bool = False) -> None:
        self.root, self.slug, self.say = Path(root), slug, say
        self.review_code = review_code  # stop before every P4 approval, so a person reads the module diffs first
        self.between = between or (lambda label: None)        # record mode: the budget check between steps
        self.clicks = 0
        self.confirm_scope = False     # the scenario's reviewer decision on changes outside the request (see below)
        self.drift_note = ("The approved design is the reference: make the code match it (drift left by this "
                           "request blocks its closing).")

    # ---------- the interface ----------

    def open(self, phase: str | None = None, select: bool = True):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
        if app.exception:
            raise ScenarioError(f"Studio did not start: {app.exception[0].value}")
        if select:
            self.select(app)
        if phase:
            app.radio(key="phase").set_value(phase).run()
        if app.exception:
            raise ScenarioError(f"unhandled exception on {phase}: {app.exception[0].value}")
        return app

    def select(self, app) -> None:
        """Select this scenario's workspace by its slug, or stop before anything is clicked. Never falls back to the
        workspace the app happens to show: a selectbox's options in a test are the displayed labels (project names),
        so the slug is set directly and the result is checked."""
        from finagent.ui.state import workspaces_root
        if workspaces_root().resolve() != self.root.resolve():
            raise ScenarioError(f"the app reads the workspaces folder {workspaces_root()}, not {self.root}; "
                                "nothing was done")
        if not (self.root / self.slug).is_dir():
            raise ScenarioError(f"workspace {self.slug} does not exist in {self.root}; nothing was done")
        boxes = [box for box in app.selectbox if box.key == "workspace"]
        try:
            if boxes and boxes[0].value != self.slug:
                boxes[0].set_value(self.slug).run()
        except Exception as exc:             # an unknown value: stop rather than stay on another workspace
            raise ScenarioError(f"workspace {self.slug} could not be selected ({exc}); nothing was done") from exc
        selected = app.session_state["workspace"] if "workspace" in app.session_state else None
        if selected != self.slug:
            raise ScenarioError(f"the app shows workspace {selected}, not {self.slug}; nothing was done")

    @staticmethod
    def messages(app) -> list[str]:
        out = []
        for kind, group in (("error", app.error), ("warning", app.warning), ("success", app.success)):
            out += [f"{kind}: {str(m.value)[:220]}" for m in group]
        return out

    @staticmethod
    def enabled(app) -> list[str]:
        return [b.key for b in app.button if not b.disabled and b.key]

    def click(self, app, key: str, required: bool = True) -> bool:
        found = [b for b in app.button if b.key == key]
        if not found or found[0].disabled:
            if required:
                raise ScenarioError(f"button {key} is {'missing' if not found else 'disabled'}; "
                                    f"enabled: {self.enabled(app)}; messages: {self.messages(app)[:3]}")
            return False
        started = time.time()
        found[0].click().run()
        self.clicks += 1
        if app.exception:
            raise ScenarioError(f"unhandled exception after {key}: {app.exception[0].value}")
        self.say(f"  {key} ({time.time() - started:.0f}s) {self.messages(app)[:2]}")
        return True

    def workspace(self):
        from finagent.artifacts.workspace import Workspace
        return Workspace.open(self.root / self.slug)

    # ---------- steps ----------

    def create(self, project: str) -> None:
        app = self.open(select=False)                 # the workspace does not exist yet
        app.text_input(key="new_project").input(project).run()
        app.text_input(key="new_slug").input(self.slug).run()
        self.click(app, "create_workspace")

    def requirements(self, idea: str, answers: str) -> None:
        app = self.open("P1")
        app.text_area(key="instruction_requirements").input(idea).run()
        self.click(app, "run_phase")
        for _ in range(3):
            app = self.open("P1")
            if not [b for b in app.button if b.key == "send_answers" and not b.disabled]:
                break
            app.text_area(key="answers_requirements").input(answers).run()
            self.click(app, "send_answers")
        self.approve("P1")

    def run_phase(self, phase: str, instruction: str = "", artifact: str = "design") -> None:
        app = self.open(phase)
        if instruction:
            app.text_area(key=f"instruction_{artifact}").input(instruction).run()
        self.click(app, "run_phase")
        self.approve(phase)

    def approve(self, phase: str) -> None:
        """Approve the proposal in review. A proposal that also changes what the request does not cover needs the
        reviewer's explicit confirmation: the scenario states it ("confirm_scope" with its reason), else the run
        stops here, as a developer who has not reviewed those changes would. With review_code, code is never
        approved here: the run stops so that the module diffs are read first."""
        if phase == "P4" and self.review_code:
            raise ScenarioError("code is submitted: review the module diffs, then approve P4 yourself")
        app = self.open(phase)
        boxes = [c for c in app.checkbox if c.key == "comment_design_scope_ack"]
        if boxes and phase == "P5":     # tests the proposal drops: a reviewer sends it back, never confirms it
            warning = next((w.value for w in app.warning if "also changes what the request" in w.value), "")
            app.text_input(key="comment_tests").input(
                f"Keep every approved test. {warning}"[:3000]).run()
            self.click(app, "reject")
            self.say(f"  tests sent back: {warning[:200]}")
            return
        if boxes and self.confirm_scope:
            boxes[0].check().run()
            self.say(f"  scope confirmed by the scenario's reviewer decision: {self.messages(app)[:1]}")
        self.click(app, "approve")
        self.between(f"approve {phase}")

    def code(self, limit: int = 80) -> None:
        """P4: accept, regenerate (modules sent back by P7), retire and generate module by module, submit, approve."""
        for _ in range(limit):
            app = self.open("P4")
            if any(self.click(app, key, required=False) for key in ("accept_module", "regenerate_module",
                                                                    "retire_modules")):
                continue
            if "reopen_module" in self.enabled(app):
                self.reopen_blocked(app)                 # the complete proposal cannot be submitted: fix it
                continue
            if self.click(app, "submit_code", required=False):
                if "reopen_module" in self.enabled(self.open("P4")):
                    continue                             # refused: reopen the module that needs the fix
                break
            if not self.click(app, "generate_module", required=False):
                break
        if self.review_code:
            raise ScenarioError("code is submitted: review the module diffs, then approve P4 yourself")
        app = self.open("P4")
        if not self.click(app, "approve", required=False):
            raise ScenarioError(f"P4 cannot be approved; enabled: {self.enabled(app)}; {self.messages(app)[:3]}")
        self.between("approve P4")

    def reopen_blocked(self, app) -> None:
        """The reviewer's decision when every module is accepted but the application as a whole cannot be submitted
        (for example nothing starts it): reopen the module that started the approved application, with the problem
        as feedback."""
        from finagent.orchestrator.deployment import find_entry
        from finagent.ui.modules import module_progress
        ws = self.workspace()
        progress = module_progress(ws)
        approved = {p: (ws.root / p).read_text(encoding="utf-8") for p in progress.reopenable if (ws.root / p).is_file()}
        entry = find_entry(approved)[0]
        named = [p for p in progress.reopenable if any(p in problem for problem in progress.blocked)]
        path = entry if entry in progress.reopenable else (named or progress.reopenable)[0]
        app.selectbox(key="comment_reopen_module").set_value(path).run()
        app.text_area(key="comment_reopen_feedback").input(
            "Fix what stops the submission: " + "; ".join(progress.blocked)[:1500]).run()
        self.say(f"  reopen {path} (submission blocked: {'; '.join(progress.blocked)[:160]})")
        self.click(app, "reopen_module")

    def tests(self, limit: int = 16) -> None:
        """P5: the Tester proposes, the tests run, and they are approved only once they pass: failures go through
        the fix loop first (diagnosis, then the Developer or the Tester), as a reviewer would."""
        from finagent.artifacts.manifest import ArtifactState as S
        self.click(self.open("P5"), "run_phase")
        for _ in range(limit):
            manifest = self.workspace().load_manifest()
            code, tests = manifest.state_of("code"), manifest.state_of("tests")
            if code == S.DRAFT:
                self.code()                                       # a fix requested from the Developer
            elif tests == S.APPROVED:
                return
            elif tests == S.STALE:
                self.retest()
            elif tests in (S.DRAFT, S.FAILED):
                self.click(self.open("P5"), "run_phase")          # sent back to the Tester
            else:                                                 # IN_REVIEW
                self.click(self.open("P5"), "resubmit_tests", required=False)
                self.click(self.open("P5"), "run_tests")
                if self.tests_pass():
                    self.approve("P5")
                    return
                self.fix_failures()                               # never approve failing tests
        raise ScenarioError("the tests did not pass within the step limit")

    def deployment(self, launches: bool = True) -> None:
        app = self.open("P6")
        if app.button(key="prepare_deployment").disabled:         # P6 needs a passing run of the approved tests
            self.click(self.open("P5"), "run_tests")
            app = self.open("P6")
        self.click(app, "prepare_deployment")
        self.click(self.open("P6"), "smoke_test", required=False)
        self.approve("P6")
        if launches:
            self.launches()

    def launches(self) -> None:
        for launch, check, stop in (("launch_app", "check_health", "stop_app"),
                                    ("launch_blank", "check_blank", "stop_blank"),
                                    ("launch_demo", "check_demo", "stop_demo")):
            if self.click(self.open("P6"), launch):
                self.click(self.open("P6"), check, required=False)
                self.click(self.open("P6"), stop, required=False)

    def fix_failures(self) -> None:
        """The developer's P5 fix loop for a failing run: every failure diagnosed by the Tester, then one routing
        decision: a code failure goes to the Developer (the module the diagnosis names, one at a time), test
        failures go back to the Tester. A requirement or environment diagnosis needs a person: the run stops."""
        from finagent.orchestrator.test_run import latest_run
        run = latest_run(self.workspace())
        for index, case in enumerate(run.failures[:8]):
            if case.nodeid not in run.diagnoses:
                self.click(self.open("P5"), f"diagnose_{index}")
        run = latest_run(self.workspace())
        routes = {i: run.diagnoses[c.nodeid].route for i, c in enumerate(run.failures[:8]) if c.nodeid in run.diagnoses}
        self.say(f"  diagnoses: {routes}")
        human = [i for i, r in routes.items() if r in ("requirements_analyst", "environment")]
        if human:
            raise ScenarioError(f"failure {human[0]} needs the developer's decision: {routes[human[0]]}")
        code = [i for i, r in routes.items() if r == "developer"]
        app = self.open("P5")
        if code:
            index = code[0]
            diagnosis = run.diagnoses[run.failures[index].nodeid]
            text = f"{diagnosis.diagnosis} {diagnosis.proposed_fix or ''}"
            boxes = [b for b in app.selectbox if b.key == f"comment_fix_module_{index}"]
            if boxes:
                named = [o for o in boxes[0].options if o in text or Path(o).stem in text
                         or Path(o).stem.replace("_", "") in text.lower().replace("_", "")]
                if named:
                    boxes[0].set_value(named[0]).run()
            self.click(app, f"request_fix_{index}")
        else:
            self.click(app, "send_failures")

    def request(self, text: str) -> None:
        app = self.open("P7")
        app.text_area(key="comment_maint_request").input(text).run()
        self.click(app, "maint_create_analyse")

    def hand_edit(self, path: str, find: str, replace: str) -> None:
        target = self.root / self.slug / path
        source = target.read_text(encoding="utf-8")
        if source.count(find) != 1:
            raise ScenarioError(f"the hand edit expects exactly one '{find[:60]}' in {path}")
        target.write_text(source.replace(find, replace), encoding="utf-8")
        self.say(f"  hand edit in {path}")

    def drift_repair(self, option: str, note: str = "") -> None:
        """A, B or C on every current drift finding. B describes approved code, so a hand-edited file is first
        proposed for the P4 review and approved there (as Studio asks), then B covers what remains."""
        if option == "B":
            for _ in range(10):
                app = self.open("P7")
                edited = [b for b in app.selectbox if b.key == "comment_maint_edited"]
                if not edited:
                    break
                if note:
                    app.text_input(key="comment_maint_drift_note").input(note).run()
                self.click(app, "maint_accept_edits")
                self.approve("P4")
        app = self.open("P7")
        chooser = app.multiselect(key="comment_maint_drift")
        chooser.set_value(list(chooser.options)).run()
        if note:
            app.text_input(key="comment_maint_drift_note").input(note).run()
        self.click(app, f"maint_drift_{option.lower()}")
        errors = [m for m in self.messages(app) if m.startswith("error:")]
        if errors:                                    # never report a scenario as done when its repair was refused
            raise ScenarioError(f"drift repair {option} was refused: {errors[0][:300]}")

    def complete(self, limit: int = 60) -> None:
        """Take the newest open request through its proposal, every phase gate and verification to closed."""
        from finagent.artifacts.manifest import ArtifactState as S
        from finagent.orchestrator import maintenance as maint
        for _ in range(limit):
            ws = self.workspace()
            record = maint.active_request(ws) or next(iter(maint.pending(ws)), None)
            if record is None:
                return
            steps = maint.progress(ws, record) if record.status in maint.ACTIVE else []
            current = maint.current_step(steps) if steps else None
            self.say(f"  request {record.status}; step "
                     f"{(current.phase, current.artifact, current.step, current.state) if current else None}")
            app = self.open("P7")
            keys = self.enabled(app)
            states = ws.load_manifest()
            if "maint_approve" in keys:
                self.click(app, "maint_approve")
                self.between("approve proposal")
            elif "maint_close" in keys:
                self.click(app, "maint_close")
            elif record.status in ("deployed", "ready_for_deployment") and current is None \
                    and not maint.verify(ws, record).ok and self.drift_blocks_close(ws, record):
                if self.review_code:                              # A, B or C is the reviewer's decision
                    raise ScenarioError("drift blocks closing the request: choose A, B or C after reading it")
                self.drift_repair("A", self.drift_note)           # the code follows the approved design
            elif current is not None and current.artifact == "tests" and states.state_of("code") == S.DRAFT:
                self.code()                                       # a fix sent to the Developer comes first
            elif current is not None and current.artifact == "tests" and states.state_of("tests") == S.STALE:
                self.retest()                                     # the fix made the tests STALE
            elif current is not None and current.step == "in_progress" and current.state == "IN_REVIEW":
                page = self.open(current.phase)
                if current.artifact == "tests":
                    self.click(page, "resubmit_tests", required=False)     # after a code fix
                    self.click(self.open("P5"), "run_tests", required=False)
                    if not self.tests_pass():
                        self.fix_failures()                              # never approve failing tests
                        continue
                if current.artifact == "deployment":
                    self.click(self.open(current.phase), "smoke_test", required=False)
                self.approve(current.phase)
            elif current is not None and current.artifact == "deployment" and current.step == "in_progress" \
                    and current.action is None and "tests fail" in current.note:
                self.fix_failures()
            elif current is not None and current.artifact == "deployment" and current.action == "request_test_run":
                self.click(self.open("P5"), "run_tests")           # P6 needs a passing run of the approved tests
            elif current is not None and current.artifact == "code" and current.state == "DRAFT":
                self.code()
            elif "maint_continue" in keys:
                self.click(app, "maint_continue")
                errors = [m for m in self.messages(app) if m.startswith("error:")]
                repeated = errors and errors == getattr(self, "_last_errors", None)
                self._last_errors = errors
                if repeated:
                    raise ScenarioError(f"Continue fails the same way twice: {errors[0][:300]}")
                if any("existing tests check the change" in m for m in self.messages(app)):
                    self.retest()                    # no requirement changed: the existing tests check the change
            elif current is not None and current.artifact == "deployment":
                page = self.open("P6")
                if page.button(key="prepare_deployment").disabled:
                    self.click(self.open("P5"), "run_tests")
                    page = self.open("P6")
                self.click(page, "prepare_deployment")
            else:
                raise ScenarioError(f"the request cannot continue; enabled: {keys}; {self.messages(app)[:3]}")
        raise ScenarioError("the request did not close within the step limit")

    @staticmethod
    def drift_blocks_close(ws, record) -> bool:
        from finagent.orchestrator import maintenance as maint
        failed = [name for name, ok, _ in maint.verify(ws, record).checks if not ok]
        return failed == ["code matches the approved design"]

    def retest(self) -> None:
        """P5 for tests made STALE by a code change: run them against the new code, then re-submit them for review
        (approval follows in its own step), or start the fix loop when they fail."""
        self.click(self.open("P5"), "run_tests")
        self.click(self.open("P5"), "resubmit_tests")      # back in review: there the failures can be sent back
        if not self.tests_pass():
            self.fix_failures()

    def tests_pass(self) -> bool:
        from finagent.orchestrator.test_run import latest_run
        run = latest_run(self.workspace())
        return run is not None and run.status == "passed"

    # ---------- outcome ----------

    def outcome(self) -> dict:
        from finagent.orchestrator import maintenance as maint
        ws = self.workspace()
        manifest = ws.load_manifest()
        digest = hashlib.sha256()
        files = sorted(p for p in ws.root.rglob("*") if p.is_file() and ".git" not in p.parts
                       and str(p.relative_to(ws.root)).startswith(DIGEST_PREFIXES)
                       and "__pycache__" not in p.parts)
        for path in files:
            digest.update(str(path.relative_to(ws.root)).encode() + b"\0" + path.read_bytes() + b"\0")
        runs = sorted((ws.root / "test_runs").glob("run-*.json"))
        last = json.loads(runs[-1].read_text(encoding="utf-8")) if runs else {}
        cases = last.get("cases", [])
        return {
            "baseline": manifest.baseline,
            "artifacts": {name: f"{r.state.value} v{r.version}" for name, r in manifest.artifacts.items()},
            "requests": [{"category": r.category, "origin": r.plan.origin if r.plan else None, "status": r.status}
                         for r in reversed(maint.requests(ws))],
            "tests": f"{sum(1 for c in cases if c.get('outcome') == 'passed')}/{len(cases)} {last.get('status')}",
            "files": len(files),
            "digest": digest.hexdigest(),
        }


def run_steps(studio: Studio, steps: list[dict]) -> None:
    actions = {
        "create": lambda s: studio.create(s["project"]),
        "requirements": lambda s: studio.requirements(s["idea"], s["answers"]),
        "design": lambda s: studio.run_phase("P2", s.get("instruction", "")),
        "refine": lambda s: studio.run_phase("P3", s["instruction"]),
        "code": lambda s: studio.code(),
        "tests": lambda s: studio.tests(),
        "deployment": lambda s: studio.deployment(s.get("launches", True)),
        "request": lambda s: studio.request(s["text"]),
        "hand_edit": lambda s: studio.hand_edit(s["path"], s["find"], s["replace"]),
        "drift_repair": lambda s: studio.drift_repair(s["option"], s.get("note", "")),
        "complete": lambda s: studio.complete(),
    }
    for step in steps:
        studio.say(f"- {step['do']}")
        actions[step["do"]](step)


def llm_calls(root: Path, slug: str, since: int) -> dict:
    """Model calls in the workspace's event log after line `since`: how many, answered from the cache, tokens."""
    path = root / slug / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()[since:] if path.is_file() else []
    calls = cached = tokens = failed = 0
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") != "llm_call":
            continue
        calls += 1
        cached += bool(event.get("from_cache"))
        failed += event.get("status") != "ok"
        tokens += int(event.get("total_tokens") or 0)
    return {"calls": calls, "from_cache": cached, "failed": failed, "tokens": tokens}


def event_count(root: Path, slug: str) -> int:
    path = root / slug / "events.jsonl"
    return len(path.read_text(encoding="utf-8").splitlines()) if path.is_file() else 0


def run_scenarios(definition: dict, root: Path, mode: str, say: Callable[[str], None] = print,
                  between: Callable[[str], None] | None = None, only: list[str] | None = None) -> dict:
    """Run every scenario of `definition` in order on workspace root/slug (already at the start state, or created by
    a 'create' step). Returns {scenario id: {outcome, calls, seconds}}."""
    if mode not in ("record", "replay"):
        raise ScenarioError("mode must be record or replay")
    os.environ["FINAGENT_LLM_MODE"] = mode
    os.environ["FINAGENT_WORKSPACES_DIR"] = str(root)
    studio = Studio(root, definition["slug"], say, between)
    results = {}
    for scenario in definition["scenarios"]:
        if only and scenario["id"] not in only:
            continue
        say(f"=== {scenario['id']}: {scenario['title']} ({mode})")
        started, since = time.time(), event_count(root, definition["slug"])
        studio.confirm_scope = bool(scenario.get("confirm_scope"))
        run_steps(studio, scenario["steps"])
        results[scenario["id"]] = {"outcome": studio.outcome(),
                                   "calls": llm_calls(root, definition["slug"], since),
                                   "seconds": round(time.time() - started)}
        say(f"=== {scenario['id']} done: {json.dumps(results[scenario['id']])}")
    return results


def compare(expected: dict, actual: dict) -> list[str]:
    """Differences between a recorded and a replayed run (empty: the replay reproduced the recording)."""
    problems = []
    for scenario, recorded in expected.items():
        replayed = actual.get(scenario)
        if replayed is None:
            problems.append(f"{scenario}: not replayed")
            continue
        for key, value in recorded["outcome"].items():
            if replayed["outcome"].get(key) != value:
                problems.append(f"{scenario}: {key} recorded {value!r}, replayed {replayed['outcome'].get(key)!r}")
        if replayed["calls"]["calls"] != replayed["calls"]["from_cache"]:
            problems.append(f"{scenario}: {replayed['calls']['calls'] - replayed['calls']['from_cache']} model "
                            "call(s) were not answered from the recording")
    return problems
