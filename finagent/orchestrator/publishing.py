"""P6 publishing: an approved release -> its own GitHub repository -> Streamlit Community Cloud -> a hosted URL.

An optional extension of P6 the project lead asked for (the blueprint keeps hosting outside the core path). Every
external write needs the developer's explicit confirmation, and nothing here ever force-pushes or deletes.

create_repository() / link_repository()  a dedicated repository for the generated app (private by default), made
                       through the authenticated GitHub CLI (`gh`), or an existing one of the developer's; never
                       FinAgent's own development repository. Recorded in publishing/publishing.json.
plan_publication()     read-only: what publishing a release would change in that repository (files added, changed,
                       removed), with the content checks (only release files, no credentials, no FinAgent or private
                       data). The plan carries a token over the release and the remote head.
publish_release()      with confirmed=True and an unchanged plan: one commit with exactly the release files on the
                       deployment branch, a normal push (never forced; a branch changed in between is refused), then
                       the remote head is read back. A rollback publishes an earlier release as a new commit.
register_streamlit_url() / check_cloud()  the URL of the app the developer created once at share.streamlit.io; the
                       check reads the app's health URL and the release record it serves (deploy/static/, Streamlit
                       static file serving), so a GitHub push is told apart from a verified redeploy. A page render
                       cannot be verified without a browser, and a private app cannot be checked without the
                       developer's Streamlit sign-in: both are reported, never assumed.
request_cloud_action() / pending_cloud_request()  chat asks; only a click in P6 confirms.
publish_readiness() / release_trace() / deployment_chat()  what is missing, the full trace of every release
                       (requirements, design, code, tests, P5 run, smoke test, package, baseline, repository commit,
                       hosted URL, verification) and the answers to deployment questions in chat.
Streamlit Community Cloud has no documented API for creating apps, so FinAgent never calls an unofficial one.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationError

from finagent.artifacts.baseline import BaselineError, BaselineStore
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.workspace import Workspace, atomic_write_text
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.deployment import (
    ARTIFACT,
    LAUNCHER,
    SECRET_NAME,
    STATIC_RELEASE_URL,
    DeploymentError,
    Release,
    ReleaseContent,
    deployment_history,
    deployment_status,
    latest_smoke,
    release_allowed,
    release_content,
    release_kind,
    releases,
)
from finagent.orchestrator.test_run import PROJECT_ROOT, TestRun

PUBLISHING_DIR = "publishing"
STATE_FILE = "publishing.json"
DEFAULT_BRANCH = "main"
MAIN_FILE = LAUNCHER
REPO_NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
FULL_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
STREAMLIT_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.streamlit\.app$")
SHARE_URL = "https://share.streamlit.io"
CLOUD_HEALTH = "/~/+/_stcore/health"                  # the app server behind Community Cloud's sign-in gate
CLOUD_RELEASE = "/~/+" + STATIC_RELEASE_URL
REDEPLOY_GRACE_SECONDS = 600                          # after this, an old release still served is a failure
GIT_TIMEOUT = 180
GH_TIMEOUT = 60
HTTP_TIMEOUT = 20
GH_CANDIDATES = ("/opt/homebrew/bin/gh", "/usr/local/bin/gh", "/usr/bin/gh")
FALLBACK_AUTHOR = ("FinAgent Studio", "finagent-studio@users.noreply.github.com")

# Credentials that must never leave in a published file (only the kind is reported, never the value)
SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenRouter key", re.compile(r"sk-or-v1-[A-Za-z0-9]{20,}")),
    ("API key (sk-...)", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("GitHub token", re.compile(r"\b(?:gh[opsur]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("hard-coded secret", re.compile(r"(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*"
                                     r"['\"][^'\"\s]{12,}['\"]")),
]
INTERNAL_NAMES = {"manifest.json", "events.jsonl", "workspace.json", "requirements.json", "changes.jsonl", ".env"}

CloudStatus = Literal["live", "outdated", "not_running", "sign_in_required", "not_found", "unreachable"]
HttpGet = Callable[[str, float], "HttpAnswer"]


class PublishingError(DeploymentError):
    pass


# ---------- records (publishing/publishing.json) ----------

class CloudTarget(BaseModel):
    """The app's dedicated repository and, once created by the developer, its Streamlit app."""

    repository: str                                   # owner/name
    url: str                                          # https://github.com/owner/name
    clone_url: str
    visibility: Literal["public", "private"]          # of the GitHub repository
    branch: str = DEFAULT_BRANCH
    main_file: str = MAIN_FILE
    created_by_finagent: bool = False
    linked_at: str
    streamlit_url: str | None = None
    app_visibility: Literal["public", "private"] | None = None   # as the developer set it in Streamlit's sharing
    registered_at: str | None = None


class CloudCheck(BaseModel):
    """One read of the hosted app (anonymous HTTPS; no sign-in)."""

    checked_at: str
    url: str
    status: CloudStatus
    server_healthy: bool | None = None
    served_version: int | None = None
    served_fingerprint: str | None = None
    expected_version: int | None = None
    release_matches: bool | None = None
    publicly_reachable: bool | None = None
    detail: str
    failure: bool = False                             # a deployment failure was detected


class Publication(BaseModel):
    """One release pushed to the dedicated repository."""

    id: str
    kind: Literal["publish", "rollback"]
    version: int
    baseline: int | None = None
    fingerprint: str
    repository: str
    branch: str
    commit: str
    previous_head: str | None = None
    pushed_at: str
    files: dict[str, str] = Field(default_factory=dict)   # path -> SHA-256
    cloud: CloudCheck | None = None
    confirmed_by_user: bool = False
    confirmed_at: str | None = None


class PublishingState(BaseModel):
    target: CloudTarget | None = None
    publications: list[Publication] = Field(default_factory=list)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _state_path(workspace: Workspace) -> Path:
    return workspace.root / PUBLISHING_DIR / STATE_FILE


def load_publishing(workspace: Workspace) -> PublishingState:
    path = _state_path(workspace)
    if not path.is_file():
        return PublishingState()
    try:
        return PublishingState.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as exc:
        raise PublishingError(f"{PUBLISHING_DIR}/{STATE_FILE} is damaged: {exc.errors()[0]['msg']}") from exc


def _save(workspace: Workspace, state: PublishingState) -> None:
    path = _state_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, state.model_dump_json(indent=2) + "\n")


def latest_publication(workspace: Workspace) -> Publication | None:
    publications = load_publishing(workspace).publications
    return publications[-1] if publications else None


# ---------- GitHub (through the authenticated GitHub CLI; the token is never read or shown) ----------

class RepoInfo(BaseModel):
    full_name: str
    url: str
    clone_url: str
    visibility: Literal["public", "private"]
    default_branch: str | None = None
    can_push: bool = False
    is_admin: bool = False


def _clean_env() -> dict[str, str]:
    """The environment for git and gh: no API keys or other secrets of FinAgent, never an interactive prompt."""
    env = {k: v for k, v in os.environ.items() if not SECRET_NAME.search(k) or k in ("GH_TOKEN", "GITHUB_TOKEN")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1",
                "NO_COLOR": "1"})
    return env


class GitHub:
    """The few GitHub operations P6 needs. Tests replace it with a fake."""

    def __init__(self, gh: str | None = None) -> None:
        self.gh = gh or shutil.which("gh") or next((c for c in GH_CANDIDATES if Path(c).is_file()), None)

    def _api(self, *args: str) -> tuple[int, str, str]:
        if self.gh is None:
            raise PublishingError("the GitHub CLI (gh) is not installed: install it and run `gh auth login`")
        try:
            done = subprocess.run([self.gh, "api", *args], capture_output=True, text=True, timeout=GH_TIMEOUT,
                                  env=_clean_env(), check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PublishingError(f"GitHub did not answer: {exc}") from exc
        return done.returncode, done.stdout, done.stderr

    def account(self) -> str | None:
        """The signed-in GitHub login, or None when the CLI is missing or not signed in."""
        try:
            code, out, _ = self._api("user", "--jq", ".login")
        except PublishingError:
            return None
        return out.strip() or None if code == 0 else None

    def repository(self, full_name: str) -> RepoInfo | None:
        """The repository, or None when it does not exist (or is not visible to this account)."""
        code, out, err = self._api(f"repos/{full_name}")
        if code != 0:
            if "404" in err or "Not Found" in err:
                return None
            raise PublishingError(f"could not read {full_name} on GitHub: {err.strip()[-300:]}")
        return _repo_info(json.loads(out))

    def create(self, name: str, private: bool, description: str) -> RepoInfo:
        code, out, err = self._api("-X", "POST", "user/repos", "-f", f"name={name}",
                                   "-F", f"private={'true' if private else 'false'}",
                                   "-f", f"description={description}", "-F", "has_wiki=false")
        if code != 0:
            raise PublishingError(f"GitHub refused to create {name}: {err.strip()[-300:]}")
        return _repo_info(json.loads(out))


def _repo_info(data: dict) -> RepoInfo:
    permissions = data.get("permissions") or {}
    return RepoInfo(full_name=data["full_name"], url=data["html_url"], clone_url=data["clone_url"],
                    visibility="private" if data.get("private") else "public",
                    default_branch=data.get("default_branch"), can_push=bool(permissions.get("push")),
                    is_admin=bool(permissions.get("admin")))


def finagent_repository() -> str | None:
    """owner/name of FinAgent Studio's own development repository (apps are never published there)."""
    try:
        url = subprocess.run(["git", "-C", str(PROJECT_ROOT), "remote", "get-url", "origin"], capture_output=True,
                             text=True, timeout=10, check=False).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    return match.group(1) if match else None


def suggested_repository_name(workspace: Workspace) -> str:
    name = re.sub(r"[^a-z0-9]+", "-", workspace.project.lower()).strip("-")
    return name[:90] or "finagent-app"


def _refuse_internal(full_name: str) -> None:
    own = finagent_repository()
    if own and own.lower() == full_name.lower():
        raise PublishingError(f"{full_name} is FinAgent Studio's own development repository; a generated app gets "
                              "its own repository")


def create_repository(workspace: Workspace, name: str, visibility: Literal["public", "private"] = "private", *,
                      confirmed: bool, github: GitHub | None = None,
                      activity_log: ActivityLog | None = None) -> CloudTarget:
    """Create the app's dedicated repository on the signed-in GitHub account (an external write: needs
    confirmed=True). Private by default."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    github = github or GitHub()
    state = load_publishing(workspace)
    if state.target is not None:
        raise PublishingError(f"this app already publishes to {state.target.repository}")
    if not REPO_NAME.match(name or "") or name in (".", ".."):
        raise PublishingError("a repository name uses letters, digits, '-', '_' or '.' (at most 100)")
    if visibility not in ("public", "private"):
        raise PublishingError("visibility is public or private")
    if not confirmed:
        raise PublishingError("creating a GitHub repository needs your explicit confirmation")
    owner = github.account()
    if owner is None:
        raise PublishingError("GitHub is not signed in here: run `gh auth login` in a Terminal")
    full_name = f"{owner}/{name}"
    _refuse_internal(full_name)
    if github.repository(full_name) is not None:
        raise PublishingError(f"{full_name} already exists: choose another name, or link it if it is this app's")
    info = github.create(name, visibility == "private",
                         f"{workspace.project}: generated with FinAgent Studio (approved, tested release)")
    target = CloudTarget(repository=info.full_name, url=info.url, clone_url=info.clone_url,
                         visibility=info.visibility, created_by_finagent=True, linked_at=_now())
    _save(workspace, state.model_copy(update={"target": target}))
    activity_log.record(event="decision", agent="developer", action="github_repository_created", artifact=ARTIFACT,
                        ok=True, refs=[info.full_name], observation=f"{info.url} ({info.visibility})")
    return target


def link_repository(workspace: Workspace, full_name: str, *, github: GitHub | None = None,
                    activity_log: ActivityLog | None = None) -> CloudTarget:
    """Use an existing repository of the developer's (read-only check: it exists and can be pushed to)."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    github = github or GitHub()
    state = load_publishing(workspace)
    if state.target is not None:
        raise PublishingError(f"this app already publishes to {state.target.repository}")
    full_name = (full_name or "").strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
    if not FULL_NAME.match(full_name):
        raise PublishingError("give the repository as owner/name")
    _refuse_internal(full_name)
    info = github.repository(full_name)
    if info is None:
        raise PublishingError(f"{full_name} does not exist or this GitHub account cannot see it")
    if not info.can_push:
        raise PublishingError(f"this GitHub account cannot push to {full_name}")
    target = CloudTarget(repository=info.full_name, url=info.url, clone_url=info.clone_url,
                         visibility=info.visibility, branch=DEFAULT_BRANCH, linked_at=_now())
    _save(workspace, state.model_copy(update={"target": target}))
    activity_log.record(event="decision", agent="developer", action="github_repository_linked", artifact=ARTIFACT,
                        ok=True, refs=[info.full_name], observation=f"{info.url} ({info.visibility})")
    return target


def unlink_repository(workspace: Workspace, activity_log: ActivityLog | None = None) -> None:
    """Forget the repository and app link here (nothing changes on GitHub or Streamlit; history is kept)."""
    state = load_publishing(workspace)
    if state.target is None:
        raise PublishingError("no repository is linked")
    _save(workspace, state.model_copy(update={"target": None}))
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="developer", action="github_repository_unlinked", artifact=ARTIFACT,
        refs=[state.target.repository], observation="link removed in FinAgent only; nothing changed on GitHub")


# ---------- content checks ----------

def _known_secret_values() -> dict[str, str]:
    """Values of secret-named settings FinAgent itself uses (environment and its .env), to make sure none is
    published. Only compared in memory; never shown or stored."""
    values = {k: v for k, v in os.environ.items() if SECRET_NAME.search(k) and len(v) >= 12}
    env_file = PROJECT_ROOT / ".env"
    if env_file.is_file():
        try:
            from dotenv import dotenv_values
            values.update({k: v for k, v in dotenv_values(env_file).items()
                           if v and SECRET_NAME.search(k) and len(v) >= 12})
        except (ImportError, OSError, ValueError):
            pass
    return values


def content_problems(files: dict[str, str]) -> list[str]:
    """Why these files must not be published: files outside the release, FinAgent's internal files, private data,
    credentials (by kind; a value is never repeated)."""
    problems = []
    secrets = _known_secret_values()
    for path, text in sorted(files.items()):
        name = path.rsplit("/", 1)[-1]
        if not release_allowed(path) or name in INTERNAL_NAMES or path.startswith(("data/", "runtime/")):
            problems.append(f"{path} is not part of the approved release")
            continue
        for kind, pattern in SECRET_PATTERNS:
            if pattern.search(text):
                problems.append(f"{path} contains what looks like a {kind}")
        for setting, value in secrets.items():
            if value in text:
                problems.append(f"{path} contains the value of {setting}")
    return problems


# ---------- git (a fresh temporary clone per operation; never a forced push) ----------

def _git(args: list[str], cwd: Path, timeout: float = GIT_TIMEOUT) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              env=_clean_env(), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PublishingError(f"git {args[0]} did not finish: {exc}") from exc
    if done.returncode != 0:
        raise PublishingError(f"git {args[0]} failed: {(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout


def remote_head(clone_url: str, branch: str) -> str | None:
    out = _git(["ls-remote", "--heads", clone_url, f"refs/heads/{branch}"], Path(tempfile.gettempdir()), 60)
    return out.split()[0] if out.strip() else None


def _checkout(target: CloudTarget, into: Path) -> str | None:
    """A working copy of the deployment branch in `into` (an empty one for a new repository); returns its head."""
    head = remote_head(target.clone_url, target.branch)
    if head is None:
        into.mkdir(parents=True)
        _git(["init", "-q", "-b", target.branch], into)
        _git(["remote", "add", "origin", target.clone_url], into)
    else:
        _git(["clone", "-q", "--branch", target.branch, "--single-branch", target.clone_url, str(into)],
             into.parent)
    return head


def _tree_files(root: Path) -> dict[str, str]:
    """path -> SHA-256 of every file in a working copy (without .git)."""
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and ".git" not in p.relative_to(root).parts}


# ---------- plan and publish ----------

class PublishPlan(BaseModel):
    kind: Literal["publish", "rollback"]
    repository: str
    url: str
    visibility: Literal["public", "private"]
    branch: str
    main_file: str
    version: int
    baseline: int | None = None
    fingerprint: str
    remote_head: str | None = None
    added: list[str] = Field(default_factory=list)
    changed: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    unchanged: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    token: str

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def up_to_date(self) -> bool:
        return not (self.added or self.changed or self.removed)


def _token(release: ReleaseContent, target: CloudTarget, head: str | None) -> str:
    return hashlib.sha256(f"{release.fingerprint}|{target.repository}|{target.branch}|{head}".encode()).hexdigest()


def _kind(workspace: Workspace, release: ReleaseContent) -> Literal["publish", "rollback"]:
    latest = latest_publication(workspace)
    return "rollback" if latest is not None and release.version < latest.version else "publish"


def plan_publication(workspace: Workspace, baseline: int | None = None) -> PublishPlan:
    """What publishing the approved release (or an earlier one: a rollback) would change. Read-only."""
    state = load_publishing(workspace)
    target = state.target
    if target is None:
        raise PublishingError("create or link the app's GitHub repository first")
    release = release_content(workspace, baseline)
    problems = content_problems(release.files)
    warnings = []
    smoke = latest_smoke(workspace)
    if baseline is None and (smoke is None or smoke.status != "passed"):
        problems.append("the approved release has no passing smoke test")
    with tempfile.TemporaryDirectory(prefix="finagent-publish-") as temp:
        work = Path(temp) / "repo"
        head = _checkout(target, work)
        remote = _tree_files(work)
    local = {p: hashlib.sha256(c.encode()).hexdigest() for p, c in release.files.items()}
    added = sorted(set(local) - set(remote))
    changed = sorted(p for p in set(local) & set(remote) if local[p] != remote[p])
    unchanged = sorted(p for p in set(local) & set(remote) if local[p] == remote[p])
    removed = sorted(set(remote) - set(local))
    latest = latest_publication(workspace)
    if head is not None and (latest is None or latest.repository != target.repository or latest.commit != head):
        warnings.append(f"the branch {target.branch} has commits FinAgent did not make (head {head[:12]}); they "
                        "stay in its history, and the files below are replaced by the release")
    if removed:
        warnings.append(f"{len(removed)} file(s) in the repository are not part of the release and will be removed "
                        f"from the branch: {', '.join(removed[:8])}" + (" ..." if len(removed) > 8 else ""))
    if target.visibility == "public":
        warnings.append("the repository is public: anyone can read the app's code")
    kind = _kind(workspace, release)
    return PublishPlan(kind=kind, repository=target.repository, url=target.url, visibility=target.visibility,
                       branch=target.branch, main_file=target.main_file, version=release.version,
                       baseline=release.baseline, fingerprint=release.fingerprint, remote_head=head, added=added,
                       changed=changed, removed=removed, unchanged=unchanged, problems=problems, warnings=warnings,
                       token=_token(release, target, head))


def _author(cwd: Path) -> list[str]:
    try:
        name = _git(["config", "--get", "user.name"], cwd, 10).strip()
        email = _git(["config", "--get", "user.email"], cwd, 10).strip()
    except PublishingError:
        name = email = ""
    if name and email:
        return []
    return ["-c", f"user.name={FALLBACK_AUTHOR[0]}", "-c", f"user.email={FALLBACK_AUTHOR[1]}"]


def publish_release(workspace: Workspace, plan: PublishPlan, *, confirmed: bool,
                    activity_log: ActivityLog | None = None) -> Publication:
    """Push exactly the release's files to the deployment branch as one commit (an external write: needs
    confirmed=True and a plan that still matches the release and the remote branch). Never forced."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    if not confirmed:
        raise PublishingError("publishing to GitHub needs your explicit confirmation")
    if not plan.ok:
        raise PublishingError("the release cannot be published: " + "; ".join(plan.problems))
    state = load_publishing(workspace)
    target = state.target
    if target is None or target.repository != plan.repository:
        raise PublishingError("the repository link changed since the review: review the publication again")
    release = release_content(workspace, plan.baseline)
    problems = content_problems(release.files)
    if problems:
        raise PublishingError("the release cannot be published: " + "; ".join(problems))
    with tempfile.TemporaryDirectory(prefix="finagent-publish-") as temp:
        work = Path(temp) / "repo"
        head = _checkout(target, work)
        if _token(release, target, head) != plan.token:
            raise PublishingError("the release or the repository changed since you reviewed it: review the "
                                  "publication again")
        for path in _tree_files(work):
            (work / path).unlink()
        for path, text in release.files.items():
            destination = work / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(text, encoding="utf-8")
            if path.endswith(".sh"):
                destination.chmod(0o755)
        _git(["add", "-A"], work)
        if head is not None and not _git(["status", "--porcelain"], work).strip():
            raise PublishingError(f"{target.repository} already holds exactly this release (v{release.version})")
        what = (f"Roll back to release v{release.version}" if plan.kind == "rollback"
                else f"Release v{release.version}")
        message = (f"{what} of {workspace.project}" + (f" (FinAgent baseline-{release.baseline})"
                                                       if release.baseline else "")
                   + "\n\nPublished by FinAgent Studio from an approved, tested P6 release after the developer's "
                     f"confirmation.\nRelease fingerprint: {release.fingerprint}\n")
        _git([*_author(work), "commit", "-q", "-m", message], work)
        commit = _git(["rev-parse", "HEAD"], work).strip()
        _git(["push", "-q", "origin", f"HEAD:refs/heads/{target.branch}"], work)   # a normal push: never forced
    pushed = remote_head(target.clone_url, target.branch)
    if pushed != commit:
        raise PublishingError(f"the push did not arrive: {target.branch} is at {pushed or 'nothing'}, expected "
                              f"{commit[:12]}")
    state = load_publishing(workspace)
    publication = Publication(
        id=f"pub-{len(state.publications) + 1:03d}", kind=plan.kind, version=release.version,
        baseline=release.baseline, fingerprint=release.fingerprint, repository=target.repository,
        branch=target.branch, commit=commit, previous_head=head, pushed_at=_now(),
        files={p: hashlib.sha256(c.encode()).hexdigest() for p, c in sorted(release.files.items())})
    _save(workspace, state.model_copy(update={"publications": [*state.publications, publication]}))
    activity_log.record(event="decision", agent="developer",
                        action="cloud_rollback_pushed" if plan.kind == "rollback" else "release_pushed",
                        artifact=ARTIFACT, version=release.version, baseline=release.baseline, ok=True,
                        refs=[publication.id, commit],
                        observation=f"{target.repository}@{target.branch} {commit[:12]} ({len(release.files)} files)"
                                    + ("; Streamlit redeploys from this branch: verify the hosted app"
                                       if target.streamlit_url else ""))
    return publication


# ---------- Streamlit Community Cloud ----------

class HttpAnswer(BaseModel):
    status: int
    location: str = ""
    text: str = ""


def _http_get(url: str, timeout: float) -> HttpAnswer:
    import requests

    answer = requests.get(url, timeout=timeout, allow_redirects=False,
                          headers={"User-Agent": "FinAgent-Studio-deployment-check"})
    return HttpAnswer(status=answer.status_code, location=answer.headers.get("location", ""),
                      text=answer.text[:4000])


def normalise_streamlit_url(url: str) -> str:
    """https://<name>.streamlit.app (Community Cloud's app domain); anything else is refused."""
    raw = (url or "").strip()
    parts = urlsplit(raw if "://" in raw else f"https://{raw}")
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not STREAMLIT_HOST.match(host) or parts.username or parts.password or parts.port:
        raise PublishingError("give the app's address on Streamlit Community Cloud, like "
                              "https://your-app-name.streamlit.app")
    return f"https://{host}"


def check_cloud(workspace: Workspace, *, http: HttpGet | None = None, record: bool = True,
                activity_log: ActivityLog | None = None) -> CloudCheck:
    """Read the hosted app anonymously: is its server healthy, and which release does it serve? A rendered page
    and a private app's content cannot be verified this way; the result says so."""
    http = http or _http_get
    state = load_publishing(workspace)
    target = state.target
    if target is None or not target.streamlit_url:
        raise PublishingError("register the app's Streamlit URL first")
    url = target.streamlit_url
    latest = state.publications[-1] if state.publications else None
    expected = latest.version if latest else None
    check = CloudCheck(checked_at=_now(), url=url, status="unreachable", expected_version=expected, detail="")
    try:
        health = http(url + CLOUD_HEALTH, HTTP_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - any network failure is reported, never raised into the interface
        check.detail = f"{url} did not answer ({type(exc).__name__})"
        return _finish_check(workspace, check, latest, record, activity_log)
    if health.status in (301, 302, 303, 307, 308) and "/-/auth" in health.location:
        check.status, check.publicly_reachable = "sign_in_required", False
        check.detail = ("Streamlit asks for a sign-in before showing this app: it is private (or shared only with "
                        "chosen viewers). FinAgent cannot sign in for you, so it cannot see whether the app runs or "
                        "which release it serves. Open the URL in your browser to check it.")
    elif health.status == 404:
        check.status, check.failure = "not_found", True
        check.detail = ("there is no Streamlit app at this address: it was not created yet, was deleted, or the "
                        "URL is mistyped")
    elif health.status == 200 and health.text.strip() == "ok":
        check.server_healthy, check.publicly_reachable = True, True
        try:
            served = http(url + CLOUD_RELEASE, HTTP_TIMEOUT)
            record_json = json.loads(served.text) if served.status == 200 else None
        except Exception:  # noqa: BLE001
            record_json = None
        if isinstance(record_json, dict):
            check.served_version = record_json.get("deployment_version")
            check.served_fingerprint = record_json.get("fingerprint")
        if latest is None:
            check.status = "live"
            check.detail = "the app server answers healthy (no release was published by FinAgent yet)"
        elif not isinstance(record_json, dict):
            check.status = "live"
            check.detail = (f"the app server answers healthy, but it does not serve FinAgent's release record at "
                            f"{CLOUD_RELEASE}, so which release runs cannot be confirmed (the host may not serve "
                            "static files); open the app to check it shows the latest changes")
        elif check.served_fingerprint == latest.fingerprint:
            check.status, check.release_matches = "live", True
            check.detail = (f"the app server answers healthy and serves release v{latest.version}, the one "
                            f"published in {latest.commit[:12]}")
        else:
            check.status, check.release_matches = "outdated", False
            serving = (f"v{check.served_version}" if check.served_version is not None
                       else "a release without FinAgent's release record")
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(latest.pushed_at)).total_seconds()
            check.failure = age > REDEPLOY_GRACE_SECONDS
            check.detail = (f"the app server answers healthy but still serves {serving}, not v{latest.version} "
                            f"(pushed {int(age // 60)} min ago). "
                            + ("Streamlit did not redeploy: open the app at share.streamlit.io, Manage app, to "
                               "read its logs, or reboot it there; or roll back." if check.failure else
                               "Streamlit usually redeploys within a few minutes: check again shortly."))
    else:
        check.status, check.server_healthy = "not_running", False
        check.failure = True
        check.detail = (f"the app exists but its server does not answer healthy (HTTP {health.status}): it may be "
                        "asleep, starting, redeploying or crashed. Open it in your browser (that also wakes it), "
                        "and read the logs at share.streamlit.io, Manage app.")
    return _finish_check(workspace, check, latest, record, activity_log)


def _finish_check(workspace: Workspace, check: CloudCheck, latest: Publication | None, record: bool,
                  activity_log: ActivityLog | None) -> CloudCheck:
    if not record:
        return check
    state = load_publishing(workspace)
    if latest is not None and state.publications and state.publications[-1].id == latest.id:
        publications = [*state.publications[:-1], latest.model_copy(update={"cloud": check})]
        _save(workspace, state.model_copy(update={"publications": publications}))
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="orchestrator", action="cloud_checked", artifact=ARTIFACT,
        version=latest.version if latest else None, baseline=latest.baseline if latest else None,
        ok=check.status == "live", status=check.status, refs=[latest.id] if latest else None,
        observation=check.detail[:280])
    return check


def wait_for_cloud(workspace: Workspace, timeout: float = 60, interval: float = 10, *, http: HttpGet | None = None,
                   activity_log: ActivityLog | None = None) -> CloudCheck:
    """Check until the hosted app serves the latest publication, a definite answer comes, or the time is up."""
    deadline = time.monotonic() + timeout
    check = check_cloud(workspace, http=http, record=False)
    while check.status == "outdated" and not check.failure and time.monotonic() + interval <= deadline:
        time.sleep(interval)
        check = check_cloud(workspace, http=http, record=False)
    return _finish_check(workspace, check, latest_publication(workspace), True, activity_log)


def register_streamlit_url(workspace: Workspace, url: str, app_visibility: Literal["public", "private"], *,
                           http: HttpGet | None = None, activity_log: ActivityLog | None = None) -> CloudCheck:
    """Record the URL of the app the developer created at share.streamlit.io, then check it."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    state = load_publishing(workspace)
    if state.target is None:
        raise PublishingError("create or link the app's GitHub repository first")
    if app_visibility not in ("public", "private"):
        raise PublishingError("app visibility is public or private")
    normalised = normalise_streamlit_url(url)
    target = state.target.model_copy(update={"streamlit_url": normalised, "app_visibility": app_visibility,
                                             "registered_at": _now()})
    _save(workspace, state.model_copy(update={"target": target}))
    activity_log.record(event="decision", agent="developer", action="streamlit_app_registered", artifact=ARTIFACT,
                        ok=True, refs=[normalised], observation=f"{normalised} (app visibility: {app_visibility}; "
                                                                f"repository {target.repository}, {target.visibility})")
    return check_cloud(workspace, http=http, activity_log=activity_log)


def confirm_rendered(workspace: Workspace, activity_log: ActivityLog | None = None) -> Publication:
    """The developer opened the hosted app and confirms the page works (what FinAgent cannot see itself)."""
    state = load_publishing(workspace)
    if not state.publications or state.target is None or not state.target.streamlit_url:
        raise PublishingError("publish a release and register the app's Streamlit URL first")
    latest = state.publications[-1].model_copy(update={"confirmed_by_user": True, "confirmed_at": _now()})
    _save(workspace, state.model_copy(update={"publications": [*state.publications[:-1], latest]}))
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="developer", action="cloud_app_confirmed", artifact=ARTIFACT,
        version=latest.version, baseline=latest.baseline, ok=True, refs=[latest.id],
        observation=f"the developer confirmed {state.target.streamlit_url} works (release v{latest.version})")
    return latest


def visibility_notes(target: CloudTarget, check: CloudCheck | None) -> list[str]:
    """Repository visibility and app visibility are separate settings; say when they need attention."""
    notes = []
    if target.visibility == "private" and target.app_visibility == "public":
        notes.append("The code stays private on GitHub while the app is public on Streamlit (allowed: set in the "
                     "app's Share settings).")
    if target.visibility == "public":
        notes.append("The GitHub repository is public: anyone can read the code.")
    if check is not None and target.app_visibility == "private" and check.publicly_reachable:
        notes.append("You registered the app as private, but anyone can open it: check its Share settings.")
    if check is not None and target.app_visibility == "public" and check.status == "sign_in_required":
        notes.append("You registered the app as public, but Streamlit asks for a sign-in: in the app's Share "
                     "settings, make it public.")
    return notes


# ---------- chat requests (chat asks; only a click in P6 confirms) ----------

CLOUD_REQUESTED = "cloud_action_requested"
CLOUD_REQUEST_DISMISSED = "cloud_request_dismissed"
CLOUD_REQUEST_DONE = {"cloud": ("release_pushed", "cloud_rollback_pushed"),
                      "local": ("deployment_launched", "deployment_rollback")}


class CloudRequest(BaseModel):
    kind: Literal["publish", "rollback"]
    target: Literal["cloud", "local"]
    baseline: int | None = None
    version: int | None = None
    reason: str
    requested_at: str


def pending_cloud_request(workspace: Workspace) -> CloudRequest | None:
    pending = None
    for event in ActivityLog(workspace.events_path).read():
        if event.event != "decision" or event.artifact != ARTIFACT:
            continue
        if event.action == CLOUD_REQUESTED:
            kind, _, where = (event.status or "publish:cloud").partition(":")
            pending = CloudRequest(kind=kind, target=where or "cloud", baseline=event.baseline,
                                   version=event.version, reason=event.why or "", requested_at=event.timestamp)
        elif pending is not None and (event.action == CLOUD_REQUEST_DISMISSED
                                      or event.action in CLOUD_REQUEST_DONE[pending.target]):
            pending = None
    return pending


def request_cloud_action(workspace: Workspace, kind: Literal["publish", "rollback"],
                         where: Literal["cloud", "local"], release: Release, reason: str,
                         activity_log: ActivityLog | None = None) -> CloudRequest:
    event = (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="developer", action=CLOUD_REQUESTED, artifact=ARTIFACT, version=release.version,
        baseline=release.baseline, status=f"{kind}:{where}", why=(reason or "").strip()[:300])
    return CloudRequest(kind=kind, target=where, baseline=release.baseline, version=release.version,
                        reason=reason, requested_at=event.timestamp)


def dismiss_cloud_request(workspace: Workspace, activity_log: ActivityLog | None = None) -> None:
    if pending_cloud_request(workspace) is None:
        raise PublishingError("there is no request to dismiss")
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="developer", action=CLOUD_REQUEST_DISMISSED, artifact=ARTIFACT)


# ---------- readiness and traceability ----------

class ReadinessItem(BaseModel):
    name: str
    ok: bool
    detail: str = ""
    required: bool = True             # needed before the first push (the repository and the app come in the flow)


def publish_readiness(workspace: Workspace, github: GitHub | None = None,
                      check_github: bool = True) -> list[ReadinessItem]:
    manifest = workspace.load_manifest()
    state = manifest.state_of(ARTIFACT)
    found = releases(workspace)
    current = next((r for r in found if r.current), None)
    items = [ReadinessItem(name="approved deployment", ok=state == ArtifactState.APPROVED,
                           detail=f"deployment is {state.value if state else 'not started'}")]
    items.append(ReadinessItem(name="release baseline", ok=current is not None,
                               detail=f"v{current.version} = baseline-{current.baseline}" if current
                               else "no approved release with a git baseline"))
    smoke = latest_smoke(workspace)
    items.append(ReadinessItem(name="smoke test", ok=smoke is not None and smoke.status == "passed",
                               detail=f"{smoke.id} {smoke.status}" if smoke else "not run"))
    if current is not None:
        try:
            problems = content_problems(release_content(workspace).files)
        except DeploymentError as exc:
            problems = [str(exc)]
        items.append(ReadinessItem(name="content check (no credentials or private files)", ok=not problems,
                                   detail="; ".join(problems) or "only release files, no credentials"))
    exported = latest_smoke(workspace, "export")
    items.append(ReadinessItem(name="clean-install verification (recommended)",
                               ok=exported is not None and exported.status == "passed", required=False,
                               detail=f"{exported.id} {exported.status}" if exported else "not run yet"))
    if check_github:
        account = (github or GitHub()).account()
        items.append(ReadinessItem(name="GitHub signed in", ok=account is not None,
                                   detail=account or "run `gh auth login` in a Terminal"))
    target = load_publishing(workspace).target
    items.append(ReadinessItem(name="dedicated repository", ok=target is not None, required=False,
                               detail=f"{target.repository} ({target.visibility})" if target
                               else "not created yet (created when you publish, private by default)"))
    if release_kind(workspace) == "script":                       # a command-line app is not hosted on Streamlit
        return items
    items.append(ReadinessItem(name="Streamlit app registered", ok=bool(target and target.streamlit_url),
                               required=False,
                               detail=(target.streamlit_url if target and target.streamlit_url
                                       else "create it once at share.streamlit.io, then register its URL")))
    return items


class ReleaseTrace(BaseModel):
    version: int
    baseline: int
    commit: str
    approved_at: str | None = None
    current: bool = False
    inputs: dict[str, int] = Field(default_factory=dict)      # requirements, design, code, tests versions
    test_run: str | None = None
    smoke: str | None = None
    exports: list[str] = Field(default_factory=list)
    publications: list[Publication] = Field(default_factory=list)
    local: list[str] = Field(default_factory=list)            # launches, rollbacks, failures here


def release_trace(workspace: Workspace) -> list[ReleaseTrace]:
    """Every release with what it was built from and where it went, newest first (read from the baselines, the
    run records, publishing.json and the activity log)."""
    store = BaselineStore(workspace)
    publications = load_publishing(workspace).publications
    events = deployment_history(workspace, limit=10_000)
    traces = []
    for release in releases(workspace):
        trace = ReleaseTrace(version=release.version, baseline=release.baseline, commit=release.commit,
                             current=release.current)
        try:
            trace.approved_at = store.commit_date(release.baseline)
            manifest = Manifest.model_validate_json(store.files_at(release.baseline, ["manifest.json"])
                                                    ["manifest.json"])
            trace.inputs = {name: record.approved_version for name, record in manifest.artifacts.items()
                            if name in ("requirements", "design", "code", "tests") and record.approved_version}
            runs = store.names_at(release.baseline, ["test_runs"])
            if runs:
                run = TestRun.model_validate_json(store.files_at(release.baseline, [runs[-1]])[runs[-1]])
                trace.test_run = (f"{run.id} {run.status}: {run.count('passed')} passed, {run.count('failed')} "
                                  f"failed (tests v{run.tests_version}, code v{run.code_version})")
            smokes = [n for n in store.names_at(release.baseline, ["deploy_runs"]) if "/smoke-" in n]
            if smokes:
                smoke = json.loads(store.files_at(release.baseline, [smokes[-1]])[smokes[-1]])
                trace.smoke = f"{smoke['id']} {smoke['status']} ({smoke.get('isolation', '')})"
        except (BaselineError, KeyError, ValueError, ValidationError):
            pass
        trace.exports = [f"{e.refs[0] if e.refs else 'export'} {e.status}" for e in events
                         if e.action == "export_verified" and e.baseline == release.baseline]
        trace.publications = [p for p in publications if p.baseline == release.baseline]
        trace.local = [f"{e.timestamp[:16].replace('T', ' ')} {e.action.removeprefix('deployment_')}"
                       for e in events if e.baseline == release.baseline
                       and e.action in ("deployment_launched", "deployment_rollback", "deployment_launch_failed",
                                       "deployment_demo_launched", "deployment_blank_launched")]
        traces.append(trace)
    return traces


# ---------- chat ----------

CHAT_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("history", re.compile(r"\bhistory\b|\bwhat happened\b|\blog\b")),
    ("rollback", re.compile(r"\broll ?back\b|\brevert\b|\bprevious version\b|\bgo back\b|\bearlier (?:version|"
                            r"release)\b")),
    ("ready", re.compile(r"\bready\b|\bcan (?:i|we) (?:publish|deploy)\b")),
    ("prepare", re.compile(r"\bprepare\b|\bpackage\b|\bget (?:it|my \w+|the \w+) ready\b")),
    ("where", re.compile(r"\bwhere\b|\burl\b|\blink\b|\baddress\b")),
    ("status", re.compile(r"\bstatus\b|\bcheck\b|\bhealthy?\b|\brunning\b|\bworking\b|\bis it up\b|\blive\b")),
    ("publish", re.compile(r"\bpublish|\bdeploy\b|\bpush\b|\bgo live\b|\bupload\b|\bhost\b")),
]


def chat_topic(message: str) -> str:
    lowered = message.lower()
    return next((topic for topic, pattern in CHAT_RULES if pattern.search(lowered)), "status")


def _items_text(items: list[ReadinessItem]) -> str:
    return "\n".join(f"- {'✓' if i.ok else '✗'} {i.name}: {i.detail}" for i in items)


def deployment_chat(workspace: Workspace, message: str, activity_log: ActivityLog | None = None,
                    github: GitHub | None = None, http: HttpGet | None = None) -> str:
    """Answer a deployment message with the project's real state. External writes are only requested here; the
    developer confirms them in P6 Deployment."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    topic = chat_topic(message)
    if topic == "history":
        return _chat_history(workspace)
    if topic == "rollback":
        return _chat_rollback(workspace, message, activity_log)
    if topic == "ready":
        items = publish_readiness(workspace, github)
        missing = [i for i in items if not i.ok and i.required]
        head = "Yes, the release is ready to publish." if not missing else "Not yet. What is missing:"
        return f"{head}\n{_items_text(items)}" + _next_step(workspace, items)
    if topic == "prepare":
        return _chat_prepare(workspace, activity_log, github)
    if topic == "where":
        return _chat_where(workspace)
    if topic == "publish":
        return _chat_publish(workspace, message, activity_log, github)
    return _chat_status(workspace, activity_log, http)


def _next_step(workspace: Workspace, items: list[ReadinessItem]) -> str:
    first = next((i for i in items if not i.ok and i.required), None) or next(
        (i for i in items if not i.ok and i.name != "clean-install verification (recommended)"), None)
    if first is None:
        return "\n\nNext: open P6 Deployment, Cloud publishing, review the publication and confirm it."
    steps = {"approved deployment": "prepare, smoke test and approve the package in P6 Deployment",
             "release baseline": "approve the package in P6 Deployment (each approval is a release)",
             "smoke test": "run the smoke test in P6 Deployment",
             "GitHub signed in": "run `gh auth login` in a Terminal",
             "dedicated repository": "create the app's repository in P6 Deployment, Cloud publishing",
             "Streamlit app registered": "publish a release, create the app once at share.streamlit.io, then "
                                         "register its URL in P6"}
    return f"\n\nNext: {steps.get(first.name, first.detail)}."


def _chat_history(workspace: Workspace) -> str:
    events = deployment_history(workspace, limit=12)
    if not events:
        return "There is no deployment activity yet."
    lines = [f"- {e.timestamp[:16].replace('T', ' ')} {e.action}" + (f" v{e.version}" if e.version else "")
             + (f" (baseline-{e.baseline})" if e.baseline else "")
             + (f": {(e.observation or e.error or '')[:140]}" if (e.observation or e.error) else "")
             for e in events]
    return "The latest deployment activity (newest first; the full history is in P6 Deployment):\n" + "\n".join(lines)


def _chat_prepare(workspace: Workspace, activity_log: ActivityLog, github: GitHub | None) -> str:
    from finagent.orchestrator.deployment import prepare_deployment, tested_code_block

    state = workspace.load_manifest().state_of(ARTIFACT)
    if state in (None, ArtifactState.DRAFT, ArtifactState.FAILED, ArtifactState.STALE):
        block = tested_code_block(workspace)
        if block:
            return f"The deployment package cannot be prepared yet: {block}."
        outcome = prepare_deployment(workspace, activity_log)
        if outcome.status != "in_review":
            return f"Preparing the deployment failed: {outcome.error}."
        return (f"The Developer prepared deployment v{outcome.version} ({', '.join(outcome.staged)}); deploy_check "
                "passed. Next, in P6 Deployment: run the smoke test (it starts the app in the sandbox, so it needs "
                "your click), then approve the package. Approval makes it a release you can publish.")
    if state == ArtifactState.IN_REVIEW:
        return ("Deployment package v{0} is waiting for your review in P6 Deployment: run the smoke test, then "
                "approve it.").format(workspace.load_manifest().artifacts[ARTIFACT].version)
    items = publish_readiness(workspace, github)
    return "The approved release is packaged for the cloud. Status:\n" + _items_text(items) + _next_step(workspace,
                                                                                                         items)


def _chat_where(workspace: Workspace) -> str:
    lines = []
    status = deployment_status(workspace)
    if status.running and status.deployment:
        lines.append(f"- On this computer: {status.deployment.url} (v{status.deployment.deployment_version})")
    else:
        lines.append("- On this computer: not running")
    state = load_publishing(workspace)
    target = state.target
    if target is None:
        lines.append("- GitHub: no repository yet")
    else:
        lines.append(f"- GitHub: {target.url} ({target.visibility}), branch {target.branch}")
        latest = state.publications[-1] if state.publications else None
        if latest:
            lines.append(f"- Published: v{latest.version} in commit {latest.commit[:12]} ({latest.pushed_at})")
        lines.append(f"- Streamlit Cloud: {target.streamlit_url} (app {target.app_visibility})" if target.streamlit_url
                     else "- Streamlit Cloud: not registered yet")
    return "Where the application is:\n" + "\n".join(lines)


def _chat_status(workspace: Workspace, activity_log: ActivityLog, http: HttpGet | None) -> str:
    lines = [_chat_where(workspace)]
    status = deployment_status(workspace)
    if status.running:
        lines.append(f"Local app: {'healthy' if status.healthy else 'not answering its health check'}.")
    elif status.stale:
        lines.append(f"Local app: {status.note}.")
    target = load_publishing(workspace).target
    if target is not None and target.streamlit_url:
        check = check_cloud(workspace, http=http, activity_log=activity_log)
        lines.append(f"Hosted app: {check.status.replace('_', ' ')} — {check.detail}")
        lines += visibility_notes(target, check)
        latest = latest_publication(workspace)
        if latest and not latest.confirmed_by_user and check.status == "live":
            lines.append("The page itself is not verified automatically: open it and confirm it in P6 Deployment.")
    elif target is not None and latest_publication(workspace):
        lines.append("Pushed to GitHub, but no Streamlit URL is registered, so the hosted app is not verified.")
    return "\n".join(lines)


def _chat_publish(workspace: Workspace, message: str, activity_log: ActivityLog, github: GitHub | None) -> str:
    items = publish_readiness(workspace, github)
    blocking = [i for i in items if not i.ok and i.required]
    if blocking:
        return "The application cannot be published yet:\n" + _items_text(items) + _next_step(workspace, items)
    current = next(r for r in releases(workspace) if r.current)
    request_cloud_action(workspace, "publish", "cloud", current, message, activity_log)
    target = load_publishing(workspace).target
    where = (f"to {target.repository} ({target.visibility}), branch {target.branch}" if target
             else "after you create its dedicated GitHub repository (private by default)")
    return (f"Ready to publish release v{current.version} (baseline-{current.baseline}) {where}. Nothing was sent "
            "yet: open P6 Deployment, Cloud publishing, review exactly what will be pushed and confirm it.")


def _chat_rollback(workspace: Workspace, message: str, activity_log: ActivityLog) -> str:
    found = releases(workspace)
    state = load_publishing(workspace)
    if state.publications and state.target is not None:
        latest = state.publications[-1]
        earlier = [p for p in reversed(state.publications) if p.version < latest.version]
        verified = next((p for p in earlier if p.confirmed_by_user or (p.cloud and p.cloud.status == "live")),
                        None)
        chosen = verified or (earlier[0] if earlier else None)
        release = next((r for r in found if chosen and r.baseline == chosen.baseline), None)
        if release is None:
            return (f"The hosted app runs the first published release (v{latest.version}); there is no earlier "
                    "published release to roll back to.")
        request_cloud_action(workspace, "rollback", "cloud", release, message, activity_log)
        return (f"Ready to roll the hosted app back to v{release.version} (baseline-{release.baseline}) by pushing it "
                f"to {state.target.repository} as a new commit (history is kept, nothing is forced). Nothing was sent "
                "yet: confirm it in P6 Deployment, Cloud publishing.")
    status = deployment_status(workspace)
    running = status.deployment.baseline if status.running and status.deployment else None
    current = next((r for r in found if r.current), None)
    reference = running or (current.baseline if current else None)
    earlier = [r for r in found if reference is not None and r.baseline < reference]
    if not earlier:
        return "There is no earlier approved release to roll back to."
    request_cloud_action(workspace, "rollback", "local", earlier[0], message, activity_log)
    return (f"Ready to roll back the local app to v{earlier[0].version} (baseline-{earlier[0].baseline}); your data is "
            "kept. It starts the app, so confirm it in P6 Deployment.")
