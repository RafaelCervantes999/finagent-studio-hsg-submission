"""Showcase export and restore (finagent/orchestrator/showcase_export.py, FR-17): only approved files and logs,
never runtime data, staging or credentials; the git history travels in history.bundle and restores every baseline."""
import subprocess

import pytest

from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.showcase_export import (BUNDLE, CACHE_ARCHIVE, CACHE_INDEX, README, REPLAY, SCENARIOS,
                                                   ShowcaseError, export_showcase, import_showcase, restore_cache)
from scripts.showcase import main

FAKE_KEY = "sk-or-v1-" + "a1b2c3d4" * 6


@pytest.fixture
def source(tmp_path):
    workspace = Workspace.create(tmp_path / "ws", "Invoice Book")
    (workspace.root / "requirements.json").write_text('{"requirements": []}\n')
    (workspace.root / "src" / "invoice.py").write_text("class Invoice:\n    pass\n")
    (workspace.root / "tests" / "test_invoice.py").write_text("def test_ok():\n    assert True\n")
    (workspace.root / "events.jsonl").write_text('{"event": "phase_started"}\n')
    store = BaselineStore(workspace)
    store.commit_baseline("approve requirements v1")
    (workspace.root / "src" / "invoice.py").write_text("class Invoice:\n    total = 0\n")
    store.commit_baseline("approve code v1")
    return workspace


def test_the_latest_baseline_and_current_logs_are_exported_without_runtime_or_unapproved_files(source, tmp_path):
    (source.root / "runtime" / "app" / "data").mkdir(parents=True)
    (source.root / "runtime" / "app" / "data" / "rows.json").write_text("[1]")
    (source.root / "staging" / "src").mkdir(parents=True, exist_ok=True)
    (source.root / "staging" / "src" / "invoice.py").write_text("unapproved proposal")
    (source.root / ".env").write_text("SOMETHING=1\n")
    (source.root / "src" / "invoice.py").write_text("hand edit, not approved\n")          # drift
    with open(source.root / "events.jsonl", "a") as log:
        log.write('{"event": "tests_run"}\n')                                              # after the baseline

    result = export_showcase(source.root, tmp_path / "out" / "s1")

    out = tmp_path / "out" / "s1"
    assert result.baseline == 2
    assert (out / "src" / "invoice.py").read_text() == "class Invoice:\n    total = 0\n"   # baseline, not drift
    assert "tests_run" in (out / "events.jsonl").read_text()                            # current log
    for never in ("runtime", "staging", ".env"):
        assert not (out / never).exists()
    assert any("not approved and were not exported" in w for w in result.warnings)
    summary = (out / README).read_text()
    assert "Invoice Book" in summary and "baseline-2" in summary and "approve code v1" in summary
    assert subprocess.run(["git", "bundle", "verify", str(out / BUNDLE)], cwd=source.root,
                          capture_output=True).returncode == 0
    assert (source.root / "src" / "invoice.py").read_text() == "hand edit, not approved\n"  # source untouched


def test_a_credential_in_a_file_refuses_the_export_without_repeating_it(source, tmp_path):
    (source.root / "src" / "config.py").write_text(f'KEY = "{FAKE_KEY}"\n')
    BaselineStore(source).commit_baseline("approve code v2")
    with pytest.raises(ShowcaseError) as error:
        export_showcase(source.root, tmp_path / "out")
    assert "src/config.py contains what looks like a OpenRouter key" in str(error.value)
    assert FAKE_KEY not in str(error.value)
    assert not (tmp_path / "out").exists()


def test_a_credential_removed_later_but_still_in_the_history_refuses_the_export(source, tmp_path):
    store = BaselineStore(source)
    (source.root / "src" / "config.py").write_text(f'KEY = "{FAKE_KEY}"\n')
    store.commit_baseline("approve code v2")
    (source.root / "src" / "config.py").unlink()
    store.commit_baseline("approve code v3")
    with pytest.raises(ShowcaseError, match="the git history contains what looks like a OpenRouter key"):
        export_showcase(source.root, tmp_path / "out")


def test_a_folder_with_other_files_is_never_overwritten_and_an_earlier_export_is_replaced_only_when_asked(
        source, tmp_path):
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "notes.txt").write_text("teammate's notes")
    with pytest.raises(ShowcaseError, match="not an export"):
        export_showcase(source.root, foreign, replace=True)
    assert (foreign / "notes.txt").read_text() == "teammate's notes"

    placeholder = tmp_path / "s1"
    placeholder.mkdir()
    (placeholder / ".gitkeep").write_text("")
    export_showcase(source.root, placeholder)                                 # only .gitkeep: allowed
    with pytest.raises(ShowcaseError, match="replace=True"):
        export_showcase(source.root, placeholder)
    assert export_showcase(source.root, placeholder, replace=True).baseline == 2


def test_a_workspace_without_a_baseline_is_not_exported(tmp_path):
    workspace = Workspace.create(tmp_path / "new", "Fresh")
    with pytest.raises(ShowcaseError, match="no baseline yet"):
        export_showcase(workspace.root, tmp_path / "out")


def test_the_export_restores_as_a_workspace_with_every_baseline(source, tmp_path):
    export_showcase(source.root, tmp_path / "s1")
    restored = import_showcase(tmp_path / "s1", tmp_path / "workspaces", "s1_restored")
    store = BaselineStore(restored)
    assert [b.number for b in store.history()] == [1, 2]
    assert restored.project == "Invoice Book" and store.is_clean()
    assert (restored.root / "staging").is_dir()
    assert restored.load_manifest().baseline == 2
    with pytest.raises(ShowcaseError, match="already exists"):
        import_showcase(tmp_path / "s1", tmp_path / "workspaces", "s1_restored")
    with pytest.raises(ShowcaseError, match="lowercase"):
        import_showcase(tmp_path / "s1", tmp_path / "workspaces", "Bad Name")


def test_the_command_line_reports_errors_without_a_traceback(source, tmp_path, capsys):
    assert main(["export", str(source.root), str(tmp_path / "s1")]) == 0
    assert "Exported baseline-2" in capsys.readouterr().out
    assert main(["import", str(tmp_path / "missing"), "--slug", "x_y", "--workspaces", str(tmp_path / "w")]) == 1
    assert "has no history.bundle" in capsys.readouterr().err


# ---------- replay: recorded answers travel with the showcase (NFR-06; Blueprint "showcase caches are committed") ----

def recorded(workspace, key="a" * 64, text="an answer"):
    workspace.cache_dir.mkdir(exist_ok=True)
    entry = {"key": key, "recorded_at": "2026-12-06T10:00:00+00:00",
             "request": {"model": "deepseek/deepseek-v4.1-flash-1017", "messages": [{"role": "user", "content": "q"}]},
             "result": {"text": text, "usage": {"total_tokens": 12}}}
    (workspace.cache_dir / f"{key}.json").write_text(__import__("json").dumps(entry))


def test_recorded_answers_and_scenarios_are_exported_as_a_reproducible_archive(source, tmp_path):
    recorded(source)
    recorded(source, key="b" * 64)
    scenarios = {"slug": "s1", "start_baseline": 1, "scenarios": [], "expected": {}}
    export_showcase(source.root, tmp_path / "one", scenarios=scenarios)
    export_showcase(source.root, tmp_path / "two", scenarios=scenarios)
    replay = tmp_path / "one" / REPLAY
    assert (replay / CACHE_ARCHIVE).read_bytes() == (tmp_path / "two" / REPLAY / CACHE_ARCHIVE).read_bytes()
    index = __import__("json").loads((replay / CACHE_INDEX).read_text())
    assert index["entries"] == 2 and index["answers"][0]["total_tokens"] == 12
    assert __import__("json").loads((replay / SCENARIOS).read_text())["start_baseline"] == 1
    assert "showcase.py verify" in (tmp_path / "one" / README).read_text()
    assert not (tmp_path / "one" / "llm_cache").exists()                   # only inside the archive


def test_a_credential_in_a_recorded_answer_refuses_the_export(source, tmp_path):
    recorded(source, text=f"use {FAKE_KEY}")
    with pytest.raises(ShowcaseError, match="credentials found") as error:
        export_showcase(source.root, tmp_path / "out")
    assert FAKE_KEY not in str(error.value) and not (tmp_path / "out").exists()


def test_import_at_a_baseline_restores_that_state_with_the_recorded_answers(source, tmp_path):
    recorded(source)
    export_showcase(source.root, tmp_path / "out")
    workspace = import_showcase(tmp_path / "out", tmp_path / "workspaces", "start", baseline=1)
    assert workspace.load_manifest().baseline == 1
    assert (workspace.root / "src" / "invoice.py").read_text() == "class Invoice:\n    pass\n"   # baseline-1
    assert [b.number for b in BaselineStore(workspace).history()] == [1]          # later baselines left out
    assert (workspace.cache_dir / f"{'a' * 64}.json").is_file()
    with pytest.raises(ShowcaseError, match="no baseline-9"):
        import_showcase(tmp_path / "out", tmp_path / "workspaces", "other", baseline=9)
    assert not (tmp_path / "workspaces" / "other").exists()


def test_only_cache_entries_are_unpacked_from_a_replay_archive(source, tmp_path):
    import io
    import tarfile
    folder = tmp_path / "evil"
    (folder / REPLAY).mkdir(parents=True)
    with tarfile.open(folder / REPLAY / CACHE_ARCHIVE, "w:gz") as tar:
        for name in ("llm_cache/../../escape.json", "llm_cache/" + "c" * 64 + ".json", "llm_cache/notes.txt"):
            data = b"{}"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    assert restore_cache(folder, source) == 1
    assert sorted(p.name for p in source.cache_dir.iterdir()) == ["c" * 64 + ".json"]
    assert not (tmp_path / "escape.json").exists()
