"""Skills on the new tree: bundled sync into a real temp home, the catalog, the prompt index and the
skills_list / skill_view handlers, judged against the goldens captured from the old code and against
the old code itself running on the same home."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from hermes_core.config.store import ConfigStore
from hermes_core.home import Home

from hermes_agent.tools.skills.index import render_index
from hermes_agent.tools.skills.sync import bundled_skills_dir, ensure_bundled
from hermes_agent.tools.skills.tools import skill_view, skills_list
from hermes_agent.tools.types import ConversationState, ToolContext

REPO = Path(__file__).resolve().parents[2]
WRAPPER = Path("/home/dev/workspaces/_refs/wt/core.sh")
TOOL_NAMES = frozenset(t["function"]["name"] for t in json.loads((REPO / "contracts/turns/text/tools.json").read_text()))


def _home(root: Path, config: str = "") -> Path:
    home = root / "home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(
        "model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:1/v1\n" + config)
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    return home


def _ctx(home: Path) -> ToolContext:
    environ = {"HOME": os.environ.get("HOME", "/")}
    config = ConfigStore(home).load(lookup=environ.get)
    return ToolContext(home=Home.at(home), cwd=home.parent, environ=environ, config=config, session_id="s1",
                       platform="cli", state=ConversationState())


def _sync(home: Path, bundled: Path | None = None):
    ctx = _ctx(home)
    return ensure_bundled(ctx.home, bundled_dir=bundled, config=ctx.config, environ=ctx.environ)


def test_tool_results_equal_the_old_code(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _sync(home)
    ctx = _ctx(home)
    golden = [m["content"] for m in json.loads((REPO / "contracts/turns/skills/final-messages.json").read_text())
              if m["role"] == "tool"]
    listed = skills_list({}, ctx).replace(str(home), "$HERMES_HOME")
    viewed = skill_view({"name": "systematic-debugging"}, ctx).replace(str(home), "$HERMES_HOME")
    assert listed == golden[0]
    assert viewed == golden[1]
    # The same conversation asking again gets the short stub; the usage sidecar counts one view.
    assert json.loads(skill_view({"name": "systematic-debugging"}, ctx))["status"] == "unchanged"
    assert json.loads((home / "skills/.usage.json").read_text())["systematic-debugging"]["view_count"] == 1


def test_prompt_index_equals_the_old_code(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _sync(home)
    ctx = _ctx(home)
    text = render_index(ctx.home, ctx.config, ctx.environ, cwd=tmp_path, platform="cli", tool_names=TOOL_NAMES,
                        toolsets=TOOL_NAMES, oneshot=True)
    golden = (REPO / "contracts/turns/text/system-prompt.txt").read_text()
    start, end = golden.index("## Skills\n"), golden.index("</available_skills>") + len("</available_skills>")
    assert text == golden[start:end]


def test_disabled_skill_is_hidden_and_refused(tmp_path: Path) -> None:
    home = _home(tmp_path, "skills:\n  disabled: [github, hermes-agent]\n")
    _sync(home)
    ctx = _ctx(home)
    names = [s["name"] for s in json.loads(skills_list({}, ctx))["skills"]]
    assert "github" not in names and "hermes-agent" in names  # hermes-agent can never be disabled
    assert "is disabled" in json.loads(skill_view({"name": "github"}, ctx))["error"]


def _bundle(root: Path) -> Path:
    bundled = root / "bundled"
    for rel, desc in (("cat/alpha", "Alpha skill."), ("cat/beta", "Beta skill."), ("hermes-agent", "Manual.")):
        (bundled / rel).mkdir(parents=True)
        (bundled / rel / "SKILL.md").write_text(f"---\nname: {rel.rsplit('/', 1)[-1]}\ndescription: {desc}\n---\n\nBody\n")
    (bundled / "cat" / "DESCRIPTION.md").write_text("Category.\n")
    return bundled


def test_manifest_rules(tmp_path: Path) -> None:
    home, bundled = _home(tmp_path), _bundle(tmp_path)
    first = _sync(home, bundled)
    assert sorted(first.copied) == ["alpha", "beta", "hermes-agent"]
    manifest = home / "skills/.bundled_manifest"
    lines = manifest.read_text().splitlines()
    assert [ln.split(":")[0] for ln in lines] == ["alpha", "beta", "hermes-agent"]
    assert (home / "skills/cat/DESCRIPTION.md").exists()
    stamp = manifest.stat().st_mtime_ns
    again = _sync(home, bundled)
    assert again.copied == again.updated == () and again.skipped == 3 and manifest.stat().st_mtime_ns == stamp

    (home / "skills/cat/alpha/SKILL.md").write_text("---\nname: alpha\ndescription: Mine.\n---\n")  # user edit
    shutil.rmtree(home / "skills/cat/beta")                                                          # user delete
    (bundled / "cat/alpha/SKILL.md").write_text("---\nname: alpha\ndescription: Upstream v2.\n---\n")
    (bundled / "hermes-agent/SKILL.md").write_text("---\nname: hermes-agent\ndescription: v2.\n---\n")
    shutil.rmtree(bundled / "cat/beta")                                                              # upstream removal
    third = _sync(home, bundled)
    assert third.user_modified == ("alpha",) and third.updated == ("hermes-agent",)
    assert "Mine." in (home / "skills/cat/alpha/SKILL.md").read_text()
    assert not (home / "skills/cat/beta").exists() and third.cleaned == ("beta",)
    assert "v2." in (home / "skills/hermes-agent/SKILL.md").read_text()


def test_user_deleted_skill_is_not_re_added(tmp_path: Path) -> None:
    home, bundled = _home(tmp_path), _bundle(tmp_path)
    _sync(home, bundled)
    shutil.rmtree(home / "skills/cat/beta")
    result = _sync(home, bundled)
    assert result.copied == () and not (home / "skills/cat/beta").exists()
    assert "beta:" in (home / "skills/.bundled_manifest").read_text()


def test_opted_out_profile_gets_only_essentials(tmp_path: Path) -> None:
    home, bundled = _home(tmp_path), _bundle(tmp_path)
    (home / ".no-bundled-skills").write_text("opted out\n")
    result = _sync(home, bundled)
    assert result.copied == ("hermes-agent",) and result.essential_only
    assert not (home / "skills/cat").exists()


def _old(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, BENCH_HOME=str(home), BENCH_CWD=str(REPO), COLUMNS="100", LINES="50", NO_COLOR="1",
               TERM="dumb", LC_ALL="C.UTF-8", TZ="UTC", HERMES_NO_UPDATE_CHECK="1")
    return subprocess.run([str(WRAPPER), *args], check=False, env=env, capture_output=True, text=True, timeout=180,
                          stdin=subprocess.DEVNULL)


@pytest.mark.skipif(not WRAPPER.exists(), reason="needs the old tree's environment wrapper")
def test_old_code_agrees_with_the_synced_home(tmp_path: Path) -> None:
    """The old tree shares the home: after our sync it lists the same skills as after its own sync,
    and its own sync then finds nothing to copy, update or call user-modified, and changes no skill file."""
    ours, theirs = _home(tmp_path / "ours"), _home(tmp_path / "theirs")
    _sync(ours)
    python = str(REPO / ".venv/bin/python")
    sync = "from tools.skills_sync import sync_skills; import json; print(json.dumps(sync_skills(quiet=True)))"
    assert json.loads(_old(theirs, python, "-c", sync).stdout.strip().splitlines()[-1])["copied"]
    assert (ours / "skills/.bundled_manifest").read_bytes() == (theirs / "skills/.bundled_manifest").read_bytes()
    files = sorted(p for p in (ours / "skills").rglob("*") if p.is_file() and p.name != ".bundled_manifest")
    before = {p: p.stat().st_mtime_ns for p in files}
    listed = _old(ours, str(REPO / ".venv/bin/hermes"), "skills", "list")
    assert listed.stdout == _old(theirs, str(REPO / ".venv/bin/hermes"), "skills", "list").stdout
    assert "39 builtin" in listed.stdout
    report = json.loads(_old(ours, python, "-c", sync).stdout.strip().splitlines()[-1])
    assert report["copied"] == report["updated"] == report["user_modified"] == report["relocated"] == []
    assert {p: p.stat().st_mtime_ns for p in files} == before


def test_bundled_dir_defaults_to_the_repo_and_honors_the_override(tmp_path: Path) -> None:
    assert bundled_skills_dir({}) == REPO / "skills"
    assert bundled_skills_dir({"HERMES_BUNDLED_SKILLS": str(tmp_path)}) == tmp_path
