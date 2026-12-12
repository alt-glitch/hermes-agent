"""Compare the offline prompt report across matching working directories and profiles."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, hermes, requires_main

pytestmark = requires_main


def run(root: Path, new: bool, *args: str) -> str:
    home = root / "home"
    command = Path(sys.executable).parent / "hermes" if new else hermes()
    env = {"HOME": str(root), "HERMES_HOME": str(home), "PATH": "/usr/bin:/bin", "TZ": "UTC",
           "NO_COLOR": "1", "HERMES_NO_UPDATE_CHECK": "1", "LC_ALL": "C.UTF-8"}
    base = environment()
    env["HERMES_RUNTIME_DIR"] = base["HERMES_RUNTIME_DIR"]
    if not new:
        env.update({key: base[key] for key in ("PYTHONPATH", "__HERMES_ACTIVATED")})
    proc = subprocess.run([command, "prompt-size", *args], env=env, cwd=root, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=90, text=True, check=True)
    return proc.stdout.replace(str(home), "$HOME")


def seed(root: Path) -> None:
    home = root / "home"
    (home / "memories").mkdir(parents=True)
    (home / "memories/MEMORY.md").write_text("Remember café.\n")
    (home / "memories/USER.md").write_text("Prefers tea.\n")
    (home / "config.yaml").write_text("model:\n  default: fake-model\nagent:\n  environment_probe: false\n")
    (root / "AGENTS.md").write_text("Project instructions.\n")
    for name in ("tea-making", "tea-serving"):
        folder = home / "skills" / "demo" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Tea 🍵\n---\nHow to {name}.\n")


@pytest.mark.parametrize("platform", ["cli", "telegram"])
def test_prompt_size_matches_main(tmp_path: Path, platform: str) -> None:
    seed(tmp_path / "old")
    seed(tmp_path / "new")
    theirs = json.loads(run(tmp_path / "old", False, "--platform", platform, "--json"))
    ours = json.loads(run(tmp_path / "new", True, "--platform", platform, "--json"))
    assert len(ours["skills_breakdown"]) == 2 and ours["memory"]["bytes"] > 0 and ours["user_profile"]["bytes"] > 0
    assert not (tmp_path / "new/home/state.db").exists()
    # The stable prompt explains structured Hermes notices (contracts/intended/REASONS.md).
    theirs["sections"][0][1] += 184
    theirs["sections"][0][2] += 182
    theirs["system_prompt"]["chars"] += 184
    theirs["system_prompt"]["bytes"] += 182
    assert ours == theirs
    if platform == "cli":
        old = run(tmp_path / "old", False)
        new = run(tmp_path / "new", True)
        assert "System prompt total" in new and "Skills by size" in new
        assert new.splitlines()[3:10] == old.splitlines()[3:10]
        assert new.splitlines()[11:] == old.splitlines()[11:]
        assert f"{ours['system_prompt']['bytes']:,} B" in new.splitlines()[2]
        assert f"{ours['sections'][0][2]:,} B" in new.splitlines()[10]
