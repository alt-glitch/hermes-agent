"""`hermes memory` (bare: the status page), `hermes memory status`, `hermes memory setup`, `hermes memory off`,
`hermes memory reset`, `hermes pause` and `hermes resume` against `main`: the same steps on two homes seeded alike
(built-in memory files, a provider named in `config.yaml`), stdout, stderr and the exit code equal at every step
(the scratch path masked), and after them the `memory` section of `config.yaml`, the memory files and the `ESTOP`
sentinel's presence equal. Needs `HERMES_MAIN`.
"""

import json
import subprocess
import sys
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from ruamel.yaml import YAML

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
SAFE = YAML(typ="safe")


def _run(side: str, root: Path, argv: list[str]) -> tuple[int, str, str]:
    home = root / "home"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "user"), "TZ": "UTC", "NO_COLOR": "1", "COLUMNS": "100"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(root))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(
        command, capture_output=True, text=True, env=env, cwd=root, stdin=subprocess.DEVNULL, timeout=120
    )
    return done.returncode, done.stdout.replace(str(root), "ROOT"), done.stderr.replace(str(root), "ROOT")


def _seed(root: Path, provider: str) -> None:
    home = root / "home"
    (home / "memories").mkdir(parents=True, exist_ok=True)
    (root / "user").mkdir(exist_ok=True)
    (home / "memories" / "MEMORY.md").write_text("a fact\n")
    (home / "memories" / "USER.md").write_text("a preference\n")
    memory = {"memory_enabled": True, "user_profile_enabled": False}
    if provider:
        memory["provider"] = provider
    with (home / "config.yaml").open("w") as handle:
        SAFE.dump({"memory": memory}, handle)


def _after(root: Path) -> str:
    home = root / "home"
    config = SAFE.load(home / "config.yaml") or {}
    files = sorted(p.name for p in (home / "memories").glob("*.md")) if (home / "memories").is_dir() else []
    return json.dumps({"memory": config.get("memory"), "files": files, "paused": (home / "ESTOP").exists()})


def _compare(tmp_path: Path, provider: str, steps: list[list[str]]) -> None:
    roots = {side: tmp_path / side for side in ("main", "new")}
    for root in roots.values():
        _seed(root, provider)
    differences = []
    for argv in steps:
        got = {side: _run(side, root, argv) for side, root in roots.items()}
        if got["main"] != got["new"]:
            differences.append((argv, got["main"], got["new"]))
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:6000]
    assert _after(roots["new"]) == _after(roots["main"])


def test_memory_with_a_catalog_provider_not_installed(tmp_path: Path) -> None:
    _compare(
        tmp_path,
        "holographic",
        [
            ["memory"],
            ["memory", "status"],
            ["memory", "setup"],
            ["memory", "setup", "holographic"],
            ["memory", "setup", "nosuch"],
            ["memory", "off"],
            ["memory", "status"],
            ["memory", "off"],
        ],
    )


def test_memory_reset_and_an_unknown_provider(tmp_path: Path) -> None:
    _compare(
        tmp_path,
        "nosuchprovider",
        [
            ["memory", "status"],
            ["memory", "reset"],
            ["memory", "reset", "--target", "user", "--yes"],
            ["memory", "status"],
            ["memory", "reset", "--yes"],
            ["memory", "reset", "--yes"],
        ],
    )


def test_pause_and_resume(tmp_path: Path) -> None:
    _compare(
        tmp_path,
        "",
        [["resume"], ["pause"], ["pause"], ["memory", "status"], ["resume"], ["resume"], ["pause"]],
    )
