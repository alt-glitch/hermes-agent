"""A config-only trust decision, with project context supplied by individual callers."""

import json
import os
import subprocess
import sys
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.cron import skills
from hermes.slash.skills import command_entries
from hermes.tools.knowledge.skills import SkillSettings, load_catalog
from hermes.tools.knowledge.skills.index import render_index
from hermes.tools.knowledge.skills.tools import skill_view
from hermes.tools.registry.types import ConversationState, ToolContext


def run(home: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HERMES_HOME": str(home), "HERMES_BUNDLED_SKILLS": str(home / "none"),
           "TERMINAL_CWD": str(cwd), "NO_COLOR": "1"}
    return subprocess.run([str(Path(sys.executable).with_name("hermes")), "skills", *args],
                          capture_output=True, text=True, check=False, cwd=cwd, env=env, timeout=20)


def skill(root: Path, name: str, description: str) -> Path:
    folder = root / "skills" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n{description}.")
    return folder


def test_project_grant_is_profile_specific_and_dangerous_changes_quarantine_before_lookup(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    repo = tmp_path / "checkout"
    cwd = repo / "src"
    cwd.mkdir(parents=True)
    (repo / ".git").write_text("gitdir: ../tree")
    own = skill(profile, "river-log", "Local edition")
    upstream = skill(repo / ".hermes", "river-log", "Project edition")
    skill(repo / ".agents", "stream-log", "Agents edition")
    store = ConfigStore(profile)
    (profile / "config.yaml").write_text("# profile comment\nskills:\n  disabled: [quiet]\n")
    assert "stream-log" not in run(profile, cwd, "list").stdout
    granted = run(profile, cwd, "trust")
    assert granted.returncode == 0 and "2 project skill(s)" in granted.stdout
    before = (profile / "config.yaml").read_text()
    assert "# profile comment" in before
    assert "Already trusted" in run(profile, cwd, "trust", str(repo)).stdout
    assert (profile / "config.yaml").read_text() == before
    assert store.user()["skills"] == {"disabled": ["quiet"], "trusted_project_dirs": [str(repo)]}
    shown = run(profile, cwd, "list")
    assert "river-log" in shown.stdout and "stream-log" in shown.stdout
    assert shown.stdout.count("project") == 2
    second = tmp_path / "other"
    second.mkdir()
    assert "stream-log" not in run(second, cwd, "list").stdout
    assert "stream-log" not in run(profile, tmp_path, "list").stdout

    home = Home.at(profile)
    config = store.load(lookup=lambda _: None)
    settings = SkillSettings.parse(home, config, {}, cwd=cwd)

    def view() -> str:
        ctx = ToolContext(home=home, cwd=cwd, environ={}, config=config, session_id="work",
                          platform="cli", state=ConversationState())
        return json.loads(skill_view({"name": "river-log"}, ctx))["content"]

    def prompt() -> str:
        return render_index(home, config, {}, cwd=cwd, platform="cli", tool_names=frozenset(),
                            toolsets=frozenset(), oneshot=False)

    def command() -> Path:
        return command_entries(settings, load_catalog(settings), "cli")["/river-log"].skill_dir

    assert command() == upstream and "Project edition" in view()
    assert "[project] Project edition" in prompt()
    loaded = skills.loader(home, config, {}, "job", workdir=str(cwd))("river-log")
    assert isinstance(loaded, skills.Skill) and "Project edition" in loaded.content
    (upstream / "binary.exe").write_bytes(b"fixture")
    assert command() == own and "Local edition" in view()
    assert "Project edition" not in prompt()
    (upstream / "binary.exe").unlink()
    assert command() == upstream
    store.set(("skills", "project_discovery"), False)
    assert "stream-log" not in run(profile, cwd, "list").stdout
    store.set(("skills", "project_discovery"), True)
    assert "Untrusted:" in run(profile, cwd, "untrust").stdout
    assert "stream-log" not in run(profile, cwd, "list").stdout


def test_discovery_never_trusts_home_parent_repo_or_redirected_skills(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "profile")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    nested = repo / "nested"
    (nested / ".git").mkdir(parents=True)
    own = skill(repo / ".agents", "river-log", "Trusted")
    outside = skill(tmp_path / "outside", "other", "Elsewhere")
    (own.parent / "redirect").symlink_to(outside, target_is_directory=True)
    (repo / ".hermes").symlink_to(tmp_path / "outside", target_is_directory=True)
    store = ConfigStore(home.path)
    store.set(("skills", "trusted_project_dirs"), [str(repo), "."])
    config = store.load(lookup=lambda _: None)

    def found(cwd: Path, env: dict[str, str]) -> list[str]:
        settings = SkillSettings.parse(home, config, env, cwd=cwd)
        return [entry.name for entry in load_catalog(settings).loadable()]

    assert found(repo, {}) == ["river-log"]
    assert not found(nested, {})
    assert not found(repo, {"HOME": str(repo)})
    (own / "hidden.py").symlink_to(outside / "SKILL.md")
    assert not found(repo, {})


def test_commands_use_requested_workspace_without_granting_trust(tmp_path: Path) -> None:
    from tests.integration.test_rpc_settings import Client

    home = tmp_path / "profile"
    trusted, other = tmp_path / "trusted", tmp_path / "other"
    for folder in (trusted, other):
        (folder / ".git").mkdir(parents=True)
        skill(folder / ".agents", "trail-journal", folder.name + " edition")
    ConfigStore(home).set(("skills", "trusted_project_dirs"), [str(trusted)])
    client = Client(home)
    try:
        def listed(cwd: Path | None) -> list[str]:
            result = client.ok("commands.list", {"cwd": str(cwd)} if cwd else {})
            return [entry["name"] for entry in result["commands"] if entry["category"] == "Skills"]

        assert not listed(None) and not listed(other)
        assert listed(trusted) == ["trail-journal"]
        assert not listed(None) and not listed(other)
        assert client.fails("commands.list", {"cwd": "../trusted"}) == "invalid_params"
        assert ConfigStore(home).user()["skills"]["trusted_project_dirs"] == [str(trusted)]
    finally:
        client.close()
