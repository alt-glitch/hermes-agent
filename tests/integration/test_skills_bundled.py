"""Explicit bundled skill maintenance against a private package directory, CLI and real sync."""

import os
import subprocess
import sys
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.skills import SkillSettings
from hermes.tools.knowledge.skills.bundled import Bundled


def run(root: Path, *args: str, answer: str = "") -> subprocess.CompletedProcess[str]:
    home = root / "home"
    home.mkdir(exist_ok=True)
    env = {**os.environ, "HERMES_HOME": str(home), "HERMES_BUNDLED_SKILLS": str(root / "bundle"),
           "HERMES_OPTIONAL_SKILLS": str(root / "optional")}
    return subprocess.run([str(Path(sys.executable).with_name("hermes")), "skills", *args],
                          cwd=home, env=env, input=answer, text=True, capture_output=True, check=False, timeout=30)


def seed(root: Path) -> Path:
    for name in ("hike", "weather"):
        folder = root / "bundle" / "travel" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\nFresh {name}.\n")
        (folder / "support.txt").write_text("original\n")
    assert run(root, "opt-in", "--sync").returncode == 0
    return root / "home" / "skills" / "travel"


def test_opt_out_requires_confirmation_for_removal_and_preserves_edited_skills(tmp_path: Path) -> None:
    local = seed(tmp_path)
    edited = local / "weather/support.txt"
    edited.write_text("rain\n")
    marker = tmp_path / "home/.no-bundled-skills"
    assert run(tmp_path, "opt-out", "--remove", answer="n\n").returncode == 0 and marker.exists()
    assert (local / "hike/SKILL.md").is_file()
    assert run(tmp_path, "opt-out", "--remove", "-y").returncode == 0
    assert not (local / "hike").exists()
    assert edited.read_text() == "rain\n"
    assert run(tmp_path, "opt-in", "--sync").returncode == 0 and not marker.exists()
    assert (local / "hike/SKILL.md").is_file()
    assert edited.read_text() == "rain\n"
    assert run(tmp_path, "reset", "weather", "--restore", answer="n\n").returncode != 0
    assert edited.read_text() == "rain\n"
    assert run(tmp_path, "reset", "weather", "--restore", "-y").returncode == 0
    assert edited.read_text() == "original\n"


def test_restore_missing_builtin_fills_only_missing_files_and_refuses_redirect(tmp_path: Path) -> None:
    local = seed(tmp_path)
    assert run(tmp_path, "opt-out", "--remove", "-y").returncode == 0
    leftover = local / "hike"
    leftover.mkdir()
    (leftover / "support.txt").write_text("retain\n")
    result = run(tmp_path, "install", "NousResearch/hermes-agent/skills/travel/hike")
    assert result.returncode == 0, result.stderr
    assert (leftover / "support.txt").read_text() == "retain\n"
    assert (leftover / "SKILL.md").is_file()
    (local / "weather").symlink_to(tmp_path, target_is_directory=True)
    assert run(tmp_path, "install", "weather").returncode != 0
    assert not (tmp_path / "SKILL.md").exists()


def test_concurrent_edit_after_preview_escapes_removal(tmp_path: Path) -> None:
    local = seed(tmp_path)
    home = Home.at(tmp_path / "home")
    env = {"HERMES_BUNDLED_SKILLS": str(tmp_path / "bundle")}
    settings = SkillSettings.parse(home, ConfigStore(home.path).load(lookup=env.get), env)
    builtins = Bundled.read(home, settings, env)
    approved = builtins.pristine()
    assert approved == ["hike", "weather"]
    path = local / "hike/support.txt"
    path.write_text("New note before removal.\n")
    assert builtins.remove(approved) == ["weather"]
    assert path.read_text() == "New note before removal.\n"
