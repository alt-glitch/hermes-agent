"""Preview the same inert command lines in both executables. No command is run."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import hermes, launcher, requires_main

pytestmark = requires_main


def _run(root: Path, side: str, config: str, *args: str) -> tuple[int, str, str]:
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    (root / "user").mkdir(exist_ok=True)
    (home / "config.yaml").write_text("_config_version: 57\n" + config)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "user"), "NO_COLOR": "1", "TZ": "UTC"}
    if side == "main":
        exe = [str(launcher()), str(hermes())]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(root))
    else:
        exe = [str(Path(sys.executable).with_name("hermes"))]
        env.update(HERMES_HOME=str(home))
    proc = subprocess.run([*exe, "approvals", *args], env=env, cwd=root, timeout=45, input="", text=True,
                          capture_output=True)
    return proc.returncode, proc.stdout.replace(str(root), "$ROOT"), proc.stderr.replace(str(root), "$ROOT")


@pytest.mark.parametrize(("config", "args"), [
    ("", []),
    ("", ["test"]),
    ("", ["test", "--", "git", "status"]),
    ("", ["test", "--json", "--", "docker", "restart", "app"]),
    ("", ["test", "--env-type", "docker", "--json", "--", "docker", "stop", "app"]),
    ("terminal:\n  backend: local\n  docker_volumes: ['/tmp:/work']\n",
     ["test", "--env-type", "docker", "--", "docker", "stop", "app"]),
    ("approvals:\n  deny: ['git push *']\n", ["test", "--json", "--", "git", "push", "origin"]),
    ("approvals:\n  deny: ['git push *']\n", ["test", "--env-type", "docker", "--", "git", "push", "origin"]),
    ("approvals:\n  mode: 'off'\n", ["test", "--json", "--", "docker", "restart", "app"]),
    ("command_allowlist: ['docker restart *']\n", ["test", "--json", "--", "docker", "restart", "app"]),
    ("", ["test", "--json", "--", "rm", "-rf", "/"]),
])
def test_verdict(tmp_path: Path, config: str, args: list[str]) -> None:
    main = _run(tmp_path / "a", "main", config, *args)
    ours = _run(tmp_path / "b", "rewrite", config, *args)
    if "--json" in args:
        payload = json.loads(ours[1])
        assert payload["exit_code"] == ours[0]
    assert ours == main
