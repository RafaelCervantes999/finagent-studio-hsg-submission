"""P6 publishing: dedicated GitHub repository, confirmed pushes of exactly the release files, Streamlit Cloud URL
registration and verification, updates, rollback, chat requests and release traceability.

External services are replaced: a fake GitHub creates local bare git repositories (real git commits and pushes, no
network) and a fake HTTP client plays Streamlit Community Cloud. One opt-in test (FINAGENT_LIVE_GITHUB=1) makes
real read-only GitHub calls."""
import json
import os
import stat
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from finagent.orchestrator import deployment as d
from finagent.orchestrator import publishing as p
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.router import IntentRouter
from tests.test_p6_deployment import make_workspace, needs_runner, orchestrator
from tests.test_p6_deployment_completeness import actions, release

APP_URL = "https://expense-tracker-demo.streamlit.app"


class FakeGitHub(p.GitHub):
    """Repositories are bare git repositories in a temporary folder."""

    def __init__(self, root: Path, login: str | None = "tester") -> None:
        super().__init__(gh="/nonexistent/gh")
        self.root, self.login, self.created = root, login, []

    def account(self):
        return self.login

    def _path(self, full_name):
        return self.root / f"{full_name.replace('/', '__')}.git"

    def repository(self, full_name):
        path = self._path(full_name)
        if not path.exists():
            return None
        private = (path / "PRIVATE").exists()
        return p.RepoInfo(full_name=full_name, url=f"https://github.com/{full_name}", clone_url=str(path),
                          visibility="private" if private else "public", default_branch="main", can_push=True,
                          is_admin=True)

    def create(self, name, private, description):
        full_name = f"{self.login}/{name}"
        path = self._path(full_name)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(path)], check=True)
        if private:
            (path / "PRIVATE").touch()
        self.created.append((name, private, description))
        return self.repository(full_name)


def clone(url, into):
    subprocess.run(["git", "clone", "-q", str(url), str(into)], check=True)
    return into


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class FakeCloud:
    """Answers like Streamlit Community Cloud: the app server behind /~/+/ and its static release record."""

    def __init__(self, workspace=None, health=(200, "ok"), serve=None, error=None):
        self.workspace, self.health, self.serve, self.error, self.calls = workspace, health, serve, error, []

    def __call__(self, url, timeout):
        self.calls.append(url)
        if self.error:
            raise self.error
        if url.endswith(p.CLOUD_HEALTH):
            status, text = self.health
            location = ("https://share.streamlit.io/-/auth/app?redirect_uri=x" if status == 303 else "")
            return p.HttpAnswer(status=status, location=location, text=text)
        if url.endswith(p.CLOUD_RELEASE):
            record = self.serve if self.serve is not None else d.release_content(self.workspace).files[
                d.STATIC_RELEASE]
            return p.HttpAnswer(status=200, text=record)
        return p.HttpAnswer(status=404)


@pytest.fixture(autouse=True)
def not_our_repo(monkeypatch):
    monkeypatch.setattr(p, "finagent_repository", lambda: "tester/finagent-studio-team")


@pytest.fixture
def github(tmp_path):
    (tmp_path / "remotes").mkdir()
    return FakeGitHub(tmp_path / "remotes")


@pytest.fixture
def released(tmp_path):
    workspace = make_workspace(tmp_path)
    release(workspace)
    return workspace


@pytest.fixture
def linked(released, github):
    p.create_repository(released, "expense-tracker", confirmed=True, github=github)
    return released


def publish(workspace, baseline=None):
    plan = p.plan_publication(workspace, baseline)
    return plan, p.publish_release(workspace, plan, confirmed=True)


# ---------- the dedicated repository ----------

@needs_runner
def test_the_repository_is_created_only_after_confirmation_private_by_default(released, github):
    with pytest.raises(p.PublishingError, match="explicit confirmation"):
        p.create_repository(released, "expense-tracker", github=github, confirmed=False)
    assert github.created == [] and p.load_publishing(released).target is None
    target = p.create_repository(released, "expense-tracker", confirmed=True, github=github)
    assert (target.repository, target.visibility, target.branch, target.main_file) == \
        ("tester/expense-tracker", "private", "main", "deploy/streamlit_app.py")
    assert github.created[0][:2] == ("expense-tracker", True) and actions(released)[-1] == "github_repository_created"
    with pytest.raises(p.PublishingError, match="already publishes to tester/expense-tracker"):
        p.create_repository(released, "other", confirmed=True, github=github)


@needs_runner
def test_finagents_own_repository_existing_names_and_bad_names_are_refused(released, github):
    for name, error in [("finagent-studio-team", "FinAgent Studio's own development repository"),
                        ("bad name!", "letters, digits"), ("..", "letters, digits")]:
        with pytest.raises(p.PublishingError, match=error):
            p.create_repository(released, name, confirmed=True, github=github)
    github.create("taken", True, "")
    with pytest.raises(p.PublishingError, match="already exists"):
        p.create_repository(released, "taken", confirmed=True, github=github)
    with pytest.raises(p.PublishingError, match="not signed in"):
        p.create_repository(released, "new-one", confirmed=True, github=FakeGitHub(github.root, login=None))
    target = p.link_repository(released, "https://github.com/tester/taken.git", github=github)   # an existing one
    assert target.repository == "tester/taken" and not target.created_by_finagent
    p.unlink_repository(released)
    with pytest.raises(p.PublishingError, match="FinAgent Studio's own"):
        p.link_repository(released, "tester/finagent-studio-team", github=github)


# ---------- publishing exactly the release ----------

@needs_runner
def test_a_confirmed_publication_pushes_exactly_the_release_files(linked, tmp_path):
    (linked.root / "deploy" / ".env").write_text("OPENROUTER_API_KEY=sk-or-v1-" + "a" * 40 + "\n")   # never sent
    data = d.runtime_dir(linked) / "app" / "data"
    data.mkdir(parents=True)
    (data / "expenses.json").write_text("[]")
    plan = p.plan_publication(linked)
    assert plan.ok and plan.kind == "publish" and plan.remote_head is None and not plan.removed
    assert set(plan.added) == set(d.release_content(linked).files)
    with pytest.raises(p.PublishingError, match="explicit confirmation"):
        p.publish_release(linked, plan, confirmed=False)
    publication = p.publish_release(linked, plan, confirmed=True)
    target = p.load_publishing(linked).target
    work = clone(target.clone_url, tmp_path / "check")
    files = sorted(str(f.relative_to(work)) for f in work.rglob("*") if f.is_file() and ".git" not in f.parts)
    assert files == sorted(d.release_content(linked).files)
    assert not any(n.endswith(".env") or n.startswith("data/") or "manifest" in n for n in files)
    assert stat.S_IMODE((work / d.RUN_SH).stat().st_mode) & 0o111
    assert git(work, "rev-parse", "HEAD") == publication.commit
    assert "Release v1 of Personal Expense Tracker" in git(work, "log", "-1", "--format=%B")
    assert publication.files == {k: v for k, v in sorted(p.load_publishing(linked).publications[0].files.items())}
    assert actions(linked)[-1] == "release_pushed"
    assert p.plan_publication(linked).up_to_date                     # nothing left to publish
    with pytest.raises(p.PublishingError, match="already holds exactly this release"):
        p.publish_release(linked, p.plan_publication(linked), confirmed=True)


@needs_runner
def test_credentials_and_private_files_block_the_publication(linked, monkeypatch):
    (linked.root / "src" / "settings.py").write_text('API_KEY = "sk-or-v1-' + "b" * 40 + '"\n')
    plan = p.plan_publication(linked)
    assert not plan.ok and any("src/settings.py contains what looks like a OpenRouter key" in x for x in plan.problems)
    with pytest.raises(p.PublishingError, match="cannot be published"):
        p.publish_release(linked, plan, confirmed=True)
    (linked.root / "src" / "settings.py").write_text('ENDPOINT = "abcdefghijklmnopqrstuvwx"\n')
    monkeypatch.setenv("SERVICE_API_KEY", "abcdefghijklmnopqrstuvwx")
    problems = p.plan_publication(linked).problems
    assert problems == ["src/settings.py contains the value of SERVICE_API_KEY"]   # named, never repeated
    assert p.content_problems({"manifest.json": "{}", "data/x.json": "[]", "events.jsonl": ""}) == [
        "data/x.json is not part of the approved release", "events.jsonl is not part of the approved release",
        "manifest.json is not part of the approved release"]


@needs_runner
def test_a_branch_changed_after_the_review_is_never_overwritten(linked, tmp_path):
    publish(linked)
    plan = p.plan_publication(linked)
    target = p.load_publishing(linked).target
    work = clone(target.clone_url, tmp_path / "someone")
    (work / "NOTES.md").write_text("edited on GitHub\n")
    git(work, "add", "-A")
    git(work, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-q", "-m", "manual edit")
    git(work, "push", "-q", "origin", "main")
    external = git(work, "rev-parse", "HEAD")
    with pytest.raises(p.PublishingError, match="changed since you reviewed it"):
        p.publish_release(linked, plan, confirmed=True)
    again = p.plan_publication(linked)
    assert again.removed == ["NOTES.md"] and any("commits FinAgent did not make" in w for w in again.warnings)
    publication = p.publish_release(linked, again, confirmed=True)
    assert publication.previous_head == external                     # added on top: the manual commit is kept
    assert external in git(clone(target.clone_url, tmp_path / "after"), "log", "--format=%H")


@needs_runner
def test_updates_and_a_rollback_are_new_commits_on_the_same_branch(linked, tmp_path):
    _, first = publish(linked)
    release(linked)                                                   # v2 approved
    plan, second = publish(linked)
    assert (plan.kind, second.version, second.previous_head) == ("publish", 2, first.commit)
    assert p.load_publishing(linked).target.repository == "tester/expense-tracker"   # the same repository
    v1 = d.releases(linked)[1]
    plan, back = publish(linked, v1.baseline)
    assert plan.kind == "rollback" and back.version == 1 and back.previous_head == second.commit
    log = git(clone(p.load_publishing(linked).target.clone_url, tmp_path / "c"), "log", "--format=%s")
    assert log.splitlines()[0].startswith("Roll back to release v1") and len(log.splitlines()) == 3
    assert [a for a in actions(linked) if a.endswith("pushed")] == ["release_pushed", "release_pushed",
                                                                    "cloud_rollback_pushed"]


# ---------- Streamlit Community Cloud ----------

def test_only_streamlit_app_addresses_are_accepted():
    assert p.normalise_streamlit_url("expense-tracker-demo.streamlit.app/") == APP_URL
    assert p.normalise_streamlit_url(f"{APP_URL}/?embed=true") == APP_URL
    for bad in ["http://expense.streamlit.app", "https://example.com", "https://x.streamlit.app.evil.com",
                "https://user:pw@x.streamlit.app", "https://share.streamlit.io/app", "https://x.streamlit.app:8443"]:
        with pytest.raises(p.PublishingError, match="streamlit.app"):
            p.normalise_streamlit_url(bad)


@needs_runner
def test_a_registered_app_serving_the_published_release_is_verified_live(linked):
    publish(linked)
    cloud = FakeCloud(linked)
    check = p.register_streamlit_url(linked, APP_URL, "public", http=cloud)
    assert (check.status, check.server_healthy, check.release_matches, check.served_version) == ("live", True, True, 1)
    assert cloud.calls == [APP_URL + p.CLOUD_HEALTH, APP_URL + p.CLOUD_RELEASE]
    assert p.latest_publication(linked).cloud.status == "live"
    assert not p.latest_publication(linked).confirmed_by_user          # rendering is not verified automatically
    assert p.confirm_rendered(linked).confirmed_by_user
    assert actions(linked)[-3:] == ["streamlit_app_registered", "cloud_checked", "cloud_app_confirmed"]
    target = p.load_publishing(linked).target
    assert p.visibility_notes(target, check) == [
        "The code stays private on GitHub while the app is public on Streamlit (allowed: set in the app's Share "
        "settings)."]


@needs_runner
def test_a_push_is_not_a_redeploy_an_old_release_is_outdated_then_a_failure(linked, monkeypatch):
    publish(linked)
    old = d.release_content(linked).files[d.STATIC_RELEASE]
    release(linked)
    publish(linked)                                                   # v2 pushed, the cloud still serves v1
    p.register_streamlit_url(linked, APP_URL, "public", http=FakeCloud(linked, serve=old))
    check = p.check_cloud(linked, http=FakeCloud(linked, serve=old))
    assert check.status == "outdated" and not check.failure and "check again shortly" in check.detail
    state = p.load_publishing(linked)
    late = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat(timespec="seconds")
    state.publications[-1] = state.publications[-1].model_copy(update={"pushed_at": late})
    p._save(linked, state)
    check = p.check_cloud(linked, http=FakeCloud(linked, serve=old))
    assert check.status == "outdated" and check.failure and "did not redeploy" in check.detail
    assert p.wait_for_cloud(linked, timeout=0, http=FakeCloud(linked)).status == "live"


@needs_runner
def test_private_missing_sleeping_and_unreachable_apps_are_reported_honestly(linked):
    publish(linked)
    p.register_streamlit_url(linked, APP_URL, "private", http=FakeCloud(linked, health=(303, "")))
    cases = {(303, ""): ("sign_in_required", False), (404, ""): ("not_found", True),
             (503, "starting"): ("not_running", True)}
    for health, (status, failure) in cases.items():
        check = p.check_cloud(linked, http=FakeCloud(linked, health=health))
        assert (check.status, check.failure, check.release_matches) == (status, failure, None)
    assert "cannot sign in for you" in p.check_cloud(linked, http=FakeCloud(linked, health=(303, ""))).detail
    assert p.check_cloud(linked, http=FakeCloud(error=OSError("offline"))).status == "unreachable"
    no_record = p.check_cloud(linked, http=FakeCloud(linked, serve="not json"))      # static files not served
    assert (no_record.status, no_record.release_matches, no_record.failure) == ("live", None, False)
    assert "cannot be confirmed" in no_record.detail
    public = p.check_cloud(linked, http=FakeCloud(linked))
    assert "You registered the app as private, but anyone can open it" in " ".join(
        p.visibility_notes(p.load_publishing(linked).target, public))


# ---------- chat: real answers, requests only ----------

@needs_runner
def test_chat_answers_from_the_project_and_only_requests_external_writes(linked, github, monkeypatch):
    monkeypatch.setattr(p, "GitHub", lambda: github)
    log = ActivityLog(linked.events_path)
    ready = p.deployment_chat(linked, "Is my application ready to publish?", log)
    assert ready.startswith("Yes, the release is ready to publish.") and "✓ GitHub signed in: tester" in ready
    reply = p.deployment_chat(linked, "Publish my approved application.", log)
    assert "Nothing was sent yet" in reply and "tester/expense-tracker (private), branch main" in reply
    request = p.pending_cloud_request(linked)
    assert (request.kind, request.target, request.version) == ("publish", "cloud", 1)
    assert p.latest_publication(linked) is None                       # chat never pushes
    publish(linked)
    assert p.pending_cloud_request(linked) is None                    # fulfilled by the confirmed push
    p.register_streamlit_url(linked, APP_URL, "public", http=FakeCloud(linked))
    where = p.deployment_chat(linked, "Where is my deployed application?", log)
    assert f"Streamlit Cloud: {APP_URL} (app public)" in where and "https://github.com/tester/expense-tracker" in where
    status = p.deployment_chat(linked, "Check its deployment status.", log, http=FakeCloud(linked))
    assert "Hosted app: live — " in status and "open it and confirm it" in status
    assert "release_pushed" in p.deployment_chat(linked, "Show my deployment history.", log)
    assert "no earlier published release" in p.deployment_chat(linked, "Roll back to the previous version.", log)
    release(linked)
    publish(linked)
    reply = p.deployment_chat(linked, "Roll back to the previous version.", log)
    assert "roll the hosted app back to v1" in reply and p.pending_cloud_request(linked).kind == "rollback"
    p.dismiss_cloud_request(linked)
    assert p.pending_cloud_request(linked) is None


@needs_runner
def test_chat_prepares_the_package_and_rolls_back_locally_without_a_repository(tmp_path, monkeypatch, github):
    monkeypatch.setattr(p, "GitHub", lambda: github)
    workspace = make_workspace(tmp_path)
    reply = p.deployment_chat(workspace, "Prepare my application for cloud deployment.")
    assert "The Developer prepared deployment v1" in reply and "smoke test" in reply
    assert workspace.load_manifest().state_of("deployment").value == "IN_REVIEW"
    assert p.deployment_chat(workspace, "Roll back to the previous version.") == \
        "There is no earlier approved release to roll back to."
    d.smoke_test(workspace)
    orchestrator(workspace, baselines=True).approve("deployment")
    release(workspace)
    reply = p.deployment_chat(workspace, "Roll back to the previous version.")
    request = p.pending_cloud_request(workspace)
    assert "roll back the local app to v1" in reply and (request.target, request.version) == ("local", 1)


@needs_runner
def test_the_orchestrator_routes_deployment_messages_without_a_model_call(linked, github, monkeypatch):
    monkeypatch.setattr(p, "GitHub", lambda: github)
    outcome = orchestrator(linked).handle_message("Is my application ready to publish?", current_phase="code")
    assert outcome.route.intent == "deployment" and outcome.route.source == "keywords"
    assert outcome.note.startswith("Yes, the release is ready to publish.")
    assert IntentRouter().route("Add a requirement that the app can be deployed").intent == "edit_requirements"


# ---------- traceability ----------

@needs_runner
def test_each_release_traces_its_inputs_tests_package_and_publication(linked):
    publish(linked)
    p.register_streamlit_url(linked, APP_URL, "public", http=FakeCloud(linked))
    (trace,) = p.release_trace(linked)
    assert trace.current and trace.version == 1 and trace.approved_at
    assert trace.inputs == {"requirements": 1, "design": 1, "code": 1, "tests": 1}
    assert trace.test_run.startswith("run-001 passed: 1 passed, 0 failed") and trace.smoke.startswith("smoke-001 passed")
    (publication,) = trace.publications
    assert publication.repository == "tester/expense-tracker" and publication.cloud.status == "live"
    assert json.loads(d.release_content(linked).files[d.RELEASE_FILE])["baseline"] == trace.baseline


@pytest.mark.skipif(os.environ.get("FINAGENT_LIVE_GITHUB") != "1", reason="real read-only GitHub check (opt-in)")
def test_real_github_read_only(monkeypatch):
    monkeypatch.undo()
    github = p.GitHub()
    login = github.account()
    own = p.finagent_repository()
    assert login and own
    info = github.repository(own)
    assert info is not None and info.can_push
    assert github.repository(f"{login}/finagent-no-such-repository-zz91x") is None
