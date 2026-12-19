"""The coding posture's workspace snapshot against `main`'s `build_coding_workspace_block`, on generated projects.

In a code workspace an interactive session's system prompt carries a snapshot of the project it starts in: its
root (the nearest of the cwd and its six parents holding a project marker), its manifests and package managers
(from lock files), the commands that verify a change (scripts/run_tests.sh, package.json scripts run with the
lock file's manager, pytest from pytest.ini or `[tool.pytest`, Makefile targets) and its context files. The
trees here are generated without git (the rewrite does not yet run a hardened git for the branch and status
lines `main` adds inside a repository), at a random depth below the root; the snapshot must be `main`'s.
"""

import json
import os
import random
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.agent.prompt.build import Extras, build
from hermes.agent.prompt.types import Host, PromptInputs
from hermes.core.clock import Instant
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home

pytestmark = requires_baseline

_MAIN = """
import json, sys
from agent.coding_context import build_coding_workspace_block
print(json.dumps([build_coding_workspace_block(cwd) for cwd in json.load(sys.stdin)]))
"""
_MARKERS = ("pyproject.toml", "setup.py", "requirements.txt", "package.json", "tsconfig.json", "Cargo.toml", "go.mod",
            "Gemfile", "CMakeLists.txt", "Makefile", "Dockerfile", "AGENTS.md", "CLAUDE.md", ".cursorrules",
            "deno.json", "pom.xml", "composer.json", "mix.exs", "pubspec.yaml", "build.gradle.kts")
_LOCKS = ("uv.lock", "poetry.lock", "Pipfile.lock", "pnpm-lock.yaml", "bun.lockb", "bun.lock", "yarn.lock",
          "package-lock.json")
_TARGETS = ("test", "tests", "lint", "typecheck", "check", "build", "fmt", "format", "dev", "start", "deploy")


def _project(root: Path, rng: random.Random) -> Path:
    project = root / "work" / "project"
    project.mkdir(parents=True)
    for name in rng.sample(_MARKERS, rng.randint(1, 5)):
        if name == "package.json":
            scripts = {t: f"run {t}" for t in rng.sample(_TARGETS, rng.randint(0, 6))}
            text = rng.choice([json.dumps({"name": "p", "scripts": scripts}), json.dumps({"name": "p"}),
                               "{not json", json.dumps(["a list"])])
        elif name == "pyproject.toml":
            text = rng.choice(["[project]\nname='p'\n", "[tool.pytest.ini_options]\naddopts='-q'\n", ""])
        elif name == "Makefile":
            targets = rng.sample(_TARGETS, rng.randint(0, 5))
            text = "".join(f"{t}:\n\techo {t}\n" for t in targets) + rng.choice(["", "  lint: indented\n", "x = 1\n"])
        else:
            text = f"# {name}\n"
        (project / name).write_text(text, encoding="utf-8")
    for lock in rng.sample(_LOCKS, rng.randint(0, 3)):
        (project / lock).write_text("", encoding="utf-8")
    if rng.random() < 0.3:
        (project / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    if rng.random() < 0.3:
        (project / "scripts").mkdir()
        (project / "scripts" / "run_tests.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    if rng.random() < 0.15:
        (project / "Makefile").write_bytes(b"x" * (300 * 1024))   # a fact file too big to read
    cwd = project
    for depth in range(rng.choice((0, 0, 1, 3, 7))):   # 7 levels down: past the marker search
        cwd = cwd / f"d{depth}"
    cwd.mkdir(parents=True, exist_ok=True)
    return cwd


def _ours(cwd: Path, home: Path) -> str:
    env = {"HOME": str(home.parent / "user"), "TZ": "UTC", "PATH": os.environ.get("PATH", ""),
           "TMPDIR": str(home.parent / "tmp")}
    inputs = PromptInputs(home=Home.at(home), cwd=cwd, scratch=home / "scratch",
                          config=ConfigStore(home).load(lookup=env.get), environ=env, model="m", provider="p",
                          platform="cli", session_id="s", started=Instant(1_800_000_000),
                          tool_names=frozenset({"terminal", "read_file"}), host=Host("Linux", wsl=False, windows=False))
    snapshot = build(inputs, Extras(oneshot=False, toolchain="", explain_files=False, now=inputs.started))
    return next((s.text for s in snapshot.sections if s.name == "workspace"), "")


def test_the_workspace_snapshot_is_mains(tmp_path: Path) -> None:
    rng = random.Random(20261215)
    home = tmp_path / "hermes-home"
    home.mkdir()
    cwds = [_project(tmp_path / f"case{i}", rng) for i in range(70)]
    theirs = run_baseline(_MAIN, [str(c) for c in cwds])
    assert sum(bool(t) for t in theirs) > 40 and sum("- Verify:" in t for t in theirs) > 15
    mismatches = [(str(c), t, o) for c, t in zip(cwds, theirs, strict=True) if t != (o := _ours(c, home))]
    assert not mismatches, json.dumps(mismatches[:3], indent=1)
