"""The terminal backend picker against `main`: `main`'s dashboard handlers (`get_terminal_backends`,
`select_terminal_backend` in hermes_cli/web_routers/tools.py, run in its own environment through `b.sh`) and the
rewrite's `tools.terminal.backends` / `tools.terminal.select`, each on its own home with the same config.yaml, .env,
HOME and stand-in container CLIs on a PATH of their own. Compared: every row (name, label, description, active,
status, detail), the active backend, and config.yaml's `terminal` section after a choice.
"""

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from ruamel.yaml import YAML
from tests.integration.test_rpc_settings import Client

pytestmark = requires_main

MAIN = """
import asyncio, json, sys
from hermes_cli.web_routers import tools
out = {"list": asyncio.run(tools.get_terminal_backends())}
choice = sys.argv[1]
if choice:
    out["select"] = asyncio.run(tools.select_terminal_backend(tools.TerminalBackendSelect(backend=choice)))
print("RESULT " + json.dumps(out))
"""

# (config.yaml, .env, {tool: script body}, a choice to write)
SCENARIOS: dict[str, tuple[str, str, dict[str, str], str]] = {
    "docker-ready": ("terminal:\n  backend: ' Docker '\n  ssh_host: build.example.org\n",
                     "MODAL_TOKEN_ID=id\nMODAL_TOKEN_SECRET=secret\n", {"docker": "exit 0"}, "SSH"),
    "podman-down": ("terminal:\n  backend: vercel_sandbox\n", "TERMINAL_SSH_HOST=h\nTERMINAL_SSH_USER=u\n"
                    "DAYTONA_API_KEY=k\n", {"podman": "exit 125"}, "daytona"),
    "docker-down": ("model:\n  default: m\n", "", {"docker": "exit 1"}, ""),
    "no-runtime": ("terminal:\n  backend: ssh\n  ssh_user: me\n", "", {}, "local"),
}


def _tools(directory: Path, scripts: dict[str, str]) -> None:
    directory.mkdir(parents=True)
    for name, body in scripts.items():
        path = directory / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _home(root: Path, config: str, env: str) -> Path:
    home = root / "home"
    home.mkdir(parents=True)
    (root / "user").mkdir()
    (home / "config.yaml").write_text(config)
    if env:
        (home / ".env").write_text(env)
    return home


def _terminal(home: Path) -> object:
    return (YAML(typ="safe").load((home / "config.yaml").read_text()) or {}).get("terminal")


def _main(root: Path, config: str, env: str, choice: str) -> dict[str, Any]:
    home = _home(root, config, env)
    script = root / "steps.py"
    script.write_text(MAIN)
    environ = {**os.environ, "BENCH_HOME": str(home), "HOME": str(root / "user"), "TZ": "UTC"}
    for name in ("HERMES_DOCKER_BINARY", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "DAYTONA_API_KEY",
                 "TERMINAL_SSH_HOST", "TERMINAL_SSH_USER"):
        environ.pop(name, None)
    command = [str(launcher()), "/usr/bin/env", f"PATH={root / 'bin'}", str(venv() / "bin" / "python"), str(script),
               choice]
    done = subprocess.run(command, capture_output=True, text=True, env=environ, timeout=300, check=False)
    line = next((x for x in (done.stdout + done.stderr).splitlines() if x.startswith("RESULT ")), None)
    assert line is not None, done.stderr[-3000:]
    out = json.loads(line[len("RESULT "):])
    return {"list": out["list"], "select": out.get("select", {}).get("backend"), "terminal": _terminal(home)}


def _new(root: Path, config: str, env: str, choice: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    home = _home(root, config, env)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", str(root / "bin"))
        patch.setenv("HOME", str(root / "user"))
        for name in ("HERMES_DOCKER_BINARY", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "DAYTONA_API_KEY",
                     "TERMINAL_SSH_HOST", "TERMINAL_SSH_USER"):
            patch.delenv(name, raising=False)
        client = Client(home)
    try:
        listing = client.ok("tools.terminal.backends")
        selected = client.ok("tools.terminal.select", {"backend": choice})["backend"] if choice else None
    finally:
        client.close()
    return {"list": listing, "select": selected, "terminal": _terminal(home)}


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_the_picker_reads_and_writes_as_mains(tmp_path: Path, scenario: str, monkeypatch: pytest.MonkeyPatch) -> None:
    config, env, scripts, choice = SCENARIOS[scenario]
    sides = {}
    for side in ("main", "new"):
        root = tmp_path / side
        _tools(root / "bin", scripts)
        sides[side] = (_main(root, config, env, choice) if side == "main"
                       else _new(root, config, env, choice, monkeypatch))
    assert sides["new"] == sides["main"]
