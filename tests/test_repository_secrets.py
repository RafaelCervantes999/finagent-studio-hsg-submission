"""NFR-02 / WP12 pre-submission scan: no credential in any file git would commit (tracked files and new files that
are not ignored), and .env stays ignored. Findings name the file and the kind of credential, never the value.

Test fixtures that need a credential-shaped string build it at run time (e.g. "sk-or-v1-" + "ab" * 24), so the
repository itself never contains one."""
import re
import subprocess
from pathlib import Path

from finagent.orchestrator.showcase_export import credential_findings

ROOT = Path(__file__).resolve().parent.parent
# A literal visibly marked as a placeholder (api_key="abc-123-not-real") is not a credential. Only the generic
# "hard-coded secret" pattern can match such a literal; real key formats (sk-or-v1-..., ghp_...) are always reported.
PLACEHOLDER = re.compile(r"""(['"])[^'"\n]*(?:not-real|fake|dummy|example|placeholder)[^'"\n]*\1""", re.IGNORECASE)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def test_no_file_git_would_commit_contains_a_credential():
    names = set(_git("ls-files").splitlines()) | set(_git("ls-files", "--others", "--exclude-standard").splitlines())
    texts = {}
    for name in sorted(names):
        path = ROOT / name
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        try:
            texts[name] = PLACEHOLDER.sub('""', path.read_text(encoding="utf-8"))
        except UnicodeDecodeError:
            continue
    assert len(texts) > 50                                   # the scan really ran over the repository
    assert credential_findings(texts) == []


def test_placeholders_are_skipped_but_real_key_formats_are_not():
    fake_line = 'api_key="abc-123-not-real-value"'
    real_shape = 'api_key="' + "sk-or-v1-" + "ab" * 24 + '"'
    assert credential_findings({"a.py": PLACEHOLDER.sub('""', fake_line)}) == []
    assert credential_findings({"b.py": PLACEHOLDER.sub('""', real_shape)}) != []


def test_the_environment_file_is_ignored_and_never_tracked():
    assert ".env" not in _git("ls-files").splitlines()
    assert subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=ROOT).returncode == 0
    assert subprocess.run(["git", "check-ignore", "-q", ".env.local"], cwd=ROOT).returncode == 0
    assert subprocess.run(["git", "check-ignore", "-q", "workspaces/x/manifest.json"], cwd=ROOT).returncode == 0
