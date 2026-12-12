"""Skills on the new tree: bundled sync into a real temp home, the catalog, the prompt index and the
skills_list / skill_view handlers, judged against the goldens captured from `main`
(`main` itself on the same home: tests/differential/test_core_skills_sync.py)."""

import json
import os
import shutil
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.skills.index import render_index
from hermes.tools.knowledge.skills.sync import bundled_skills_dir, ensure_bundled
from hermes.tools.knowledge.skills.tools import skill_view, skills_list
from hermes.tools.registry.types import ConversationState, ToolContext

REPO = Path(__file__).resolve().parents[2]
TOOL_CONTRACT = REPO / "contracts/turns/text/tools.json"
TOOL_NAMES = frozenset(t["function"]["name"] for t in json.loads(TOOL_CONTRACT.read_text()))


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
        name = rel.rsplit("/", 1)[-1]
        (bundled / rel / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n\nBody\n")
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


def test_bundled_dir_defaults_to_the_repo_and_honors_the_override(tmp_path: Path) -> None:
    assert bundled_skills_dir({}) == REPO / "skills"
    assert bundled_skills_dir({"HERMES_BUNDLED_SKILLS": str(tmp_path)}) == tmp_path
