"""An explicit curator model pass, exercised through both the CLI and the maintenance worker."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from tests.e2e.fake_provider import serve
from tests.integration.test_agent_session import bodies, provider
from tests.integration.test_child_checkpoint import PLUGIN
from tests.integration.test_curator_snapshots import command
from tests.integration.test_plugin_memory import CONFIG, install
from tests.integration.test_rpc_settings import Client
from tests.integration.test_tools_skill_manage import skill
from tests.integration.test_write_approval import command as slash

from hermes.core import fs
from hermes.core.home import Home
from hermes.services import maintenance
from hermes.store.sessions import open_temporary_state


def _library(root: Path) -> Path:
    local = root / "skills"
    for name in ("tea", "disabled", "personal"):
        path = local / name
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(skill(name))
    rows = {name: {"created_by": "agent", "use_count": 2} for name in ("tea", "disabled")}
    (local / ".usage.json").write_text(json.dumps(rows))
    return local


def _report(root: Path) -> dict:
    data = json.loads((root / "skills" / ".curator_state").read_text())
    report = Path(data["last_report_path"])
    assert report.parent == root / "logs" / "curator"
    assert (report / "REPORT.md").is_file()
    return json.loads((report / "run.json").read_text())


def test_no_candidate_means_no_model_even_with_consolidation_enabled(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("curator:\n  consolidate: true\nskills:\n  disabled: [tea, disabled]\n")
    _library(tmp_path)
    assert "skipped (no candidates)" in command(tmp_path, "run")
    report = _report(tmp_path)
    assert not report["model"] and report["llm_summary"] == "skipped (no candidates)"
    assert not (tmp_path / "state.db").exists()


def _step(tool: str, **arguments: str) -> dict:
    return {"tool_calls": [{"name": tool, "arguments": arguments}]}


@pytest.mark.parametrize("preview", [False, True])
def test_a_cli_review_has_only_guarded_skill_tools(tmp_path: Path, preview: bool) -> None:
    patch = _step("skill_manage", action="patch", name="tea", old_string="Step one.", new_string="Infuse.")
    steps = [patch, _step("skill_view", name="tea"), patch, {"text": "Review complete."}]
    settings = "skills:\n  disabled: [disabled]\n  index_desc_limit: 173\n"
    with provider(tmp_path, steps, settings) as (home, _env, log):
        local = _library(home.path)
        usage = (local / ".usage.json").read_bytes()
        args = ["--dry-run"] if preview else []
        output = command(home.path, "run", "--sync", "--consolidate", *args)
        assert "Review complete." in output
        calls = bodies(log)
        assert len(calls) == 4
        allowed = {"skills_list", "skill_view"} if preview else {"skills_list", "skill_view", "skill_manage"}
        for call in calls:
            assert {tool["function"]["name"] for tool in call["tools"]} == allowed
        prompt = calls[0]["messages"][-1]["content"]
        assert "CURATOR" in prompt and "173 chars" in prompt
        assert "Agent-created skills (1)" in prompt and "- tea  provenance=agent" in prompt
        assert "- personal " not in prompt and "- disabled " not in prompt
        assert ("DRY-RUN" in prompt) == preview
        data = json.loads((local / ".curator_state").read_text())
        record = _report(home.path)
        assert record["model"] == "fake-model" and record["llm_final"] == "Review complete."
        assert record["llm_error"] is None
        assert record["tool_call_counts"] == {"skill_manage": 2, "skill_view": 1}
        assert not (home.path / "state.db").exists() and not (home.path / ":memory:").exists()
        assert not (local / ".bundled_manifest").exists()
        if preview:
            assert "last_run_at" not in data and not data.get("run_count")
            assert (local / ".usage.json").read_bytes() == usage
            assert (local / "tea" / "SKILL.md").read_text() == skill("tea")
            assert not (local / ".curator_ledger.jsonl").exists()
            assert not (local / ".curator_backups").exists()
        else:
            assert data["run_count"] == 1
            assert "has not been loaded" in str(calls[1]["messages"][-1])
            assert (local / "tea" / "SKILL.md").read_text() == skill("tea", "Infuse.\n")
            entry, = map(json.loads, (local / ".curator_ledger.jsonl").read_text().splitlines())
            assert entry["action"] == "patch" and entry["actor"] == "curator"
            snapshot, = (local / ".curator_backups").glob("*/manifest.json")
            assert json.loads(snapshot.read_text())["reason"] == "pre-curator-run"


def test_configured_automatic_review_follows_the_selected_profile_once(tmp_path: Path) -> None:
    settings = "curator:\n  consolidate: true\n  min_idle_hours: 0\n"
    with provider(tmp_path, [{"text": "Scheduled review."}], settings) as (home, env, log):
        local = _library(home.path)
        state = local / ".curator_state"
        state.write_text('{"last_run_at":"2020-01-01T00:00:00Z","run_count":5}')
        assert "Scheduled review." in maintenance.review(home, env, automatic=True)
        assert not maintenance.review(home, env, automatic=True)
        assert json.loads(state.read_text())["run_count"] == 6
        assert _report(home.path)["llm_final"] == "Scheduled review."
        assert len(bodies(log)) == 1


def test_ordinary_pruning_never_requires_a_provider(tmp_path: Path) -> None:
    _library(tmp_path)
    summary = maintenance.review(Home.at(tmp_path), {})
    assert "checked" in summary and not (tmp_path / "skills" / ".curator_backups").exists()


@pytest.mark.parametrize("name", ["personal", "disabled", "pinned"])
def test_a_curator_cannot_edit_excluded_or_pinned_skills_even_if_it_names_them(tmp_path: Path, name: str) -> None:
    steps = [_step("skill_view", name=name),
             _step("skill_manage", action="patch", name=name, old_string="Step one.", new_string="Infuse."),
             {"text": "Nothing changed."}]
    with provider(tmp_path, steps, "skills:\n  disabled: [disabled]\ncurator:\n  consolidate: true\n") as (
        home, env, log,
    ):
        local = _library(home.path)
        if name == "pinned":
            (local / name).mkdir()
            (local / name / "SKILL.md").write_text(skill(name))
            stats = json.loads((local / ".usage.json").read_text())
            stats[name] = {"pinned": True, "created_by": "agent"}
            (local / ".usage.json").write_text(json.dumps(stats))
        assert "Nothing changed." in maintenance.review(home, env)
        assert len(bodies(log)) == 3
        assert (local / name / "SKILL.md").read_text() == skill(name)
        assert not (local / ".curator_ledger.jsonl").exists()
        assert not (home.path / "pending").exists()


def test_transient_store_has_one_private_in_memory_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    with closing(open_temporary_state()) as first, closing(open_temporary_state()) as second:
        first.write(lambda conn: conn.execute("CREATE TABLE evidence (value INT)"))
        assert first.read(lambda conn: conn.execute("PRAGMA database_list").fetchone()) == (0, "main", "")
        assert first.read(lambda conn: conn.execute("SELECT * FROM evidence").fetchall()) == []
        assert second.read(lambda conn: conn.execute("SELECT name FROM sqlite_master WHERE name='evidence'").fetchall()
                           ) == []
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("required", [True, False])
def test_curator_checkpoint_provider_has_no_chat_callbacks(tmp_path: Path, required: bool) -> None:
    settings = CONFIG + f"compression:\n  checkpoint_required: {required}\ncurator:\n  consolidate: true\n"
    with provider(tmp_path, [{"text": "Ready."}], settings) as (home, env, log):
        _library(home.path)
        observed = install(home.path, PLUGIN + "\nFAILURE = None\n")
        assert "Ready." in maintenance.review(home, env)
        if required:
            rows = observed.read_text().splitlines()
            key = rows[0].split()[0]
            assert rows == [f"{key} init curator None", f"{key} shutdown"]
        else:
            assert not observed.exists()
        body, = bodies(log)
        assert "private recall" not in str(body) and "parent prompt" not in str(body)


@pytest.mark.parametrize("legacy", [True, False])
def test_curator_endpoint_receives_only_its_own_overrides(tmp_path: Path, legacy: bool) -> None:
    reviewed = tmp_path / "review.jsonl"
    reviewer = serve([{"text": "Reviewed."}], reviewed, "Auxiliary")
    try:
        route = (f"    provider: custom\n    model: review\n"
                 f"    base_url: http://127.0.0.1:{reviewer.server_address[1]}/v1\n"
                 "    api_key: synthetic-reviewer\n    extra_body: {review_marker: scoped}\n")
        settings = "  api_key: primary-only\n  default_headers: {X-Only-Primary: primary-only}\n"
        if legacy:
            settings += "auxiliary:\n  curator: {provider: custom, model: ''}\ncurator:\n  auxiliary:\n" + route
        else:
            settings += "curator:\n  auxiliary: {provider: other, model: old}\nauxiliary:\n  curator:\n" + route
        with provider(tmp_path, [{"text": "Primary."}], settings) as (home, env, primary):
            _library(home.path)
            assert "Reviewed." in maintenance.review(home, env, consolidate=True)
            assert not primary.exists() or not primary.read_bytes()
            request, = map(json.loads, reviewed.read_text().splitlines())
            assert request["body"]["model"] == "review"
            assert request["body"]["review_marker"] == "scoped"
            assert request["headers"]["authorization"] == "Bearer synthetic-reviewer"
            assert "primary-only" not in str(request)
    finally:
        reviewer.shutdown()
        reviewer.server_close()


def test_a_second_process_cannot_start_a_review_while_a_model_pass_is_active(tmp_path: Path) -> None:
    local = _library(tmp_path)
    with fs.FileLock(tmp_path / "curator.run.lock"), ThreadPoolExecutor(1) as pool:
        competing = pool.submit(maintenance.review, Home.at(tmp_path), {}, consolidate=True)
        with pytest.raises(ValueError, match="already running"):
            competing.result(timeout=5)
    assert not (local / ".curator_state").exists()


@pytest.mark.parametrize("stale", ["", "source", "target"])
def test_a_proposed_merge_needs_approval_and_preserves_the_reviewed_revision(tmp_path: Path, stale: str) -> None:
    settings = "skills:\n  write_approval: true\ncurator:\n  consolidate: true\n"
    steps = [_step("skill_view", name="tea"), _step("skill_view", name="drinks"),
             _step("skill_manage", action="delete", name="tea", absorbed_into="drinks"), {"text": "Suggested."}]
    with provider(tmp_path, steps, settings) as (home, env, _log):
        local = _library(home.path)
        source = local / "tea" / "SKILL.md"
        (local / "drinks").mkdir()
        (local / "drinks" / "SKILL.md").write_text(skill("drinks", "All about tea."))
        records = json.loads((local / ".usage.json").read_text())
        records["drinks"] = {"created_by": "agent"}
        (local / ".usage.json").write_text(json.dumps(records))
        assert "Suggested." in maintenance.review(home, env)
        assert source.exists() and not (local / ".archive").exists()
        assert _report(home.path)["consolidated"] == []
        staged, = (home.path / "pending" / "skills").glob("*.json")
        proposal = json.loads(staged.read_text())
        assert proposal["origin"] == "background_review" and proposal["payload"]["_curator"]
        changed = source if stale == "source" else local / "drinks" / "SKILL.md"
        if stale:
            changed.write_text(skill(changed.parent.name, "edited after review"))
        with closing(Client(home.path)) as client:
            output = slash(client, f"/skills approve {staged.stem}")
        if stale:
            assert "Approved 0" in output and source.exists()
            assert changed.read_text() == skill(changed.parent.name, "edited after review")
            assert staged.is_file()
        else:
            assert "Approved 1" in output and not source.exists() and not staged.exists()
            assert (local / ".archive" / "tea" / "SKILL.md").read_text() == skill("tea")


def test_a_forbidden_tool_request_cannot_escape_the_curator_dispatch_table(tmp_path: Path) -> None:
    attempts = [_step("write_file", path="unexpected", content="text"), {"text": "Stopped."}]
    with provider(tmp_path, attempts, "curator:\n  consolidate: true\n") as (home, env, log):
        _library(home.path)
        assert "Stopped." in maintenance.review(home, env)
        assert not (home.path / "unexpected").exists()
        first, second = bodies(log)
        assert "write_file" not in {row["function"]["name"] for row in first["tools"]}
        assert second["messages"][-1]["content"] == (
            "Tool 'write_file' does not exist in this session. Available tools: skill_manage, skill_view, skills_list"
        )


def test_preview_with_no_skills_has_a_readable_report_but_no_schedule(tmp_path: Path) -> None:
    output = command(tmp_path, "run", "--consolidate", "--dry-run")
    assert "skipped (no candidates)" in output
    assert _report(tmp_path)["counts"]["after"] == 0
    report = json.loads((tmp_path / "skills" / ".curator_state").read_text())["last_report_path"]
    status = command(tmp_path, "status")
    assert "  last run:       never\n" in status and f"  last report:    {report}\n" in status
