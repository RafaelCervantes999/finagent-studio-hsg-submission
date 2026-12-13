"""Context packs never read outside the workspace. No network calls."""
import os

import pytest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.context import ContextBuilder, ContextError

REQUIREMENTS = RequirementsDocument.model_validate({"project": "P", "requirements": [{
    "id": "REQ-001", "title": "T", "statement": "The system shall work.",
    "acceptance": [{"given": "a", "when": "b", "then": "c"}]}]})
DESIGN = DesignModel.model_validate({"project": "P", "classes": [{"id": "CLS-Money", "name": "Money"}]})


@pytest.fixture
def workspace(tmp_path):
    workspace = Workspace.create(tmp_path / "ws", "P")
    workspace.save_requirements(REQUIREMENTS)
    workspace.save_design(DESIGN)
    manifest = Manifest()
    for name in ("requirements", "design", "code"):
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)
    workspace.save_manifest(manifest)
    return workspace


def test_path_traversal_is_refused(tmp_path, workspace):
    (tmp_path / "secret.txt").write_text("API key would be here")
    with pytest.raises(ContextError, match="refused to read '../secret.txt'"):
        ContextBuilder(workspace).for_tester_diagnosis(failure="x", test_path="../secret.txt")


def test_symlink_escape_is_refused(tmp_path, workspace):
    secret = tmp_path / "outside.py"
    secret.write_text("SECRET = 'do not read'\n")
    os.symlink(secret, workspace.root / "src" / "money.py")  # src/money.py points outside
    with pytest.raises(ContextError, match="resolves outside the workspace"):
        ContextBuilder(workspace).for_developer(modules=["Money"])
        