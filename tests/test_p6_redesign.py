"""P6 Deployment redesign markup (pure HTML builders; no Streamlit, no network): overview blocks from real state,
environment card heads and facts, cloud publishing steps from the publishing record, and the artifact chips."""
from types import SimpleNamespace as NS

from finagent.ui.deployment_views import (
    CLOUD_STEPS,
    cloud_block,
    cloud_progress,
    cloud_steps_html,
    env_facts_html,
    env_head_html,
    environments_block,
    file_chips_html,
    overview_blocks_html,
    package_block,
    release_block,
)


def target(url=None):
    return NS(repository="me/expense-tracker", streamlit_url=url, visibility="private", branch="main")


def publication(status=None, matches=None, confirmed=False):
    cloud = NS(status=status, release_matches=matches) if status else None
    return NS(version=1, cloud=cloud, confirmed_by_user=confirmed)


def test_overview_blocks_say_what_the_release_and_package_are():
    release = NS(version=1, baseline=7)
    assert release_block("APPROVED", release)[2:] == ("v1 (baseline-7)", "Ready to deploy", "good")
    assert release_block("STALE", release)[3:] == ("Inputs changed: prepare again", "warn")
    assert release_block(None, None)[2] == "No release yet"
    assert environments_block({}, approved=True)[2:4] == ("3 available", "Saved · Blank · Demo")
    assert environments_block({"saved": True, "demo": True}, approved=True)[2:4] == ("2 running", "Saved · Populated")
    assert environments_block({}, approved=False)[2] == "Not available"
    assert package_block(1, exported=False)[2:4] == ("Ready", "Self-contained export")
    assert package_block(1, exported=True)[2] == "v1 exported" and package_block(None, False)[2] == "Not available"
    html = overview_blocks_html([release_block("APPROVED", release), package_block(1, False)])
    assert html.count('class="fa-ov ') == 2 and "fa-ov-good" in html and "v1 (baseline-7)" in html


def test_cloud_block_and_progress_follow_the_publishing_record():
    none = NS(target=None, publications=[])
    assert cloud_block(none, cli=False)[2:4] == ("Ready", "Streamlit Community Cloud · not set up yet")
    assert cloud_block(None, cli=False)[2] == "Paused"
    assert cloud_progress(none, cli=False) == (1, set())
    linked = NS(target=target(), publications=[])
    assert cloud_block(linked, False)[2] == "Repository linked" and cloud_progress(linked, False) == (2, {1})
    pushed = NS(target=target(), publications=[publication()])
    assert cloud_progress(pushed, False) == (3, {1, 2}) and cloud_progress(pushed, True) == (2, {1, 2})
    registered = NS(target=target("https://x.streamlit.app"), publications=[publication("live", True)])
    assert cloud_progress(registered, False) == (4, {1, 2, 3})
    assert cloud_block(registered, False)[2:4] == ("v1 live", "Verified on Streamlit")
    done = NS(target=target("https://x.streamlit.app"), publications=[publication("live", True, confirmed=True)])
    assert cloud_progress(done, False) == (4, {1, 2, 3, 4})


def test_cloud_steps_mark_done_and_current_and_cli_has_two():
    html = cloud_steps_html(2, {1})
    assert html.count('<li class="fa-cstep') == 4 and all(name.replace("&", "&amp;") in html for name in CLOUD_STEPS)
    assert '<li class="fa-cstep fa-cstep-now"><span class="fa-cstep-n">2<' in html and "fa-cstep-done" in html
    assert cloud_steps_html(1, set(), count=2).count('<li class="fa-cstep') == 2


def test_environment_head_and_facts():
    assert "STOPPED" in env_head_html("saved", running=False) and "Saved Data" in env_head_html("saved", False)
    assert "RUNNING" in env_head_html("demo", running=True) and "fa-env-icon-demo" in env_head_html("demo", True)
    assert "NOT ANSWERING" in env_head_html("blank", running=True, healthy=False)
    deployment = NS(url="http://127.0.0.1:8513", deployment_version=1, baseline=7, rollback=False,
                    started_at="2026-12-08T03:15:00+00:00")
    facts = env_facts_html("BLANK", deployment, True, None, "It started with <no> records.")
    assert 'aria-label="BLANK running"><dt>URL</dt><dd><a href="http://127.0.0.1:8513"' in facts
    assert "v1 · baseline-7" in facts and "2026-12-08 03:15 UTC" in facts and "&lt;no&gt;" in facts
    assert "not answering (timeout)" in env_facts_html("DEMO", deployment, False, "timeout")


def test_artifact_chips_escape_paths():
    assert file_chips_html(["deploy/run.sh", "<x>"]).count('class="fa-file-chip"') == 2
    assert "&lt;x&gt;" in file_chips_html(["<x>"])
