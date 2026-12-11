"""The terminal and process_manage tools on the docker backend: a real daemon, a real container of
`debian:trixie-slim` (pulled once when missing). Skipped where docker or its daemon is absent."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec import isolated
from hermes.tools.exec.process_manage import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.types import ConversationState, ToolContext

IMAGE = "debian:trixie-slim"


def _daemon() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    try:
        return subprocess.run([docker, "version"], capture_output=True, timeout=20, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


pytestmark = [pytest.mark.platforms("linux"),
              pytest.mark.skipif(not _daemon(), reason="docker or its daemon is not available")]


def _containers(profile: str) -> list[str]:
    out = subprocess.run(["docker", "ps", "-a", "-q", "--filter", "label=hermes-agent=1",
                          "--filter", f"label=hermes-profile={profile}"], capture_output=True, text=True, check=True)
    return out.stdout.split()


def _context(tmp: Path, yaml: str, session: str = "conv-a", profile: str | None = None) -> ToolContext:
    home_dir = tmp / "root" / "profiles" / profile if profile else tmp / "home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (tmp / "work").mkdir(exist_ok=True)
    (home_dir / "config.yaml").write_text(f"terminal:\n  backend: docker\n  docker_image: {IMAGE}\n{yaml}",
                                          encoding="utf-8")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp), "TMPDIR": str(tmp)}
    home = Home.at(home_dir)
    return ToolContext(home=home, cwd=(tmp / "work").resolve(), environ=environ,
                       config=ConfigStore(Path(os.fspath(home))).load(lookup=environ.get), session_id=session,
                       platform="cli", state=ConversationState())


@pytest.fixture(scope="module", autouse=True)
def image() -> None:
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False).returncode != 0:
        subprocess.run(["docker", "pull", IMAGE], capture_output=True, check=True, timeout=600)


@pytest.fixture
def throwaway(tmp_path: Path) -> Iterator[ToolContext]:
    ctx = _context(tmp_path, "  container_persistent: false\n  docker_network: false\n")
    yield ctx
    ctx.state.close()


def run(ctx: ToolContext, **args: object) -> dict:
    return json.loads(terminal(args, ctx))


def test_directory_and_exports_carry_inside_the_container(throwaway: ToolContext) -> None:
    assert run(throwaway, command="pwd")["output"] == "/root"
    assert run(throwaway, command="mkdir -p /srv/x && cd /srv/x && export K=v")["cwd"] == "/srv/x"
    assert run(throwaway, command='echo "$K $PWD"; exit 4') == {"output": "v /srv/x", "exit_code": 4, "error": None}
    late = run(throwaway, command="sleep 20", timeout=2)
    assert (late["exit_code"], late["output"]) == (124, "[Command timed out after 2s]")
    assert run(throwaway, command="echo next")["output"] == "next"


def test_no_network_and_no_host_files(throwaway: ToolContext) -> None:
    links = run(throwaway, command="ls /sys/class/net")["output"].split()
    assert links == ["lo"]
    assert run(throwaway, command=f"ls {throwaway.cwd}")["exit_code"] != 0
    assert isolated(throwaway.config, throwaway.environ)


def test_background_process_in_the_container(throwaway: ToolContext) -> None:
    started = run(throwaway, command="for i in 1 2 3; do echo tick$i; sleep 0.3; done; exit 3", background=True)
    sid = started["session_id"]
    waited = json.loads(process_manage({"action": "wait", "session_id": sid, "timeout": 30}, throwaway))
    assert (waited["status"], waited["exit_code"], waited["output"]) == ("exited", 3, "tick1\ntick2\ntick3\n")
    sleeper = run(throwaway, command="sleep 300", background=True)["session_id"]
    time.sleep(1)
    killed = json.loads(process_manage({"action": "kill", "session_id": sleeper}, throwaway))
    assert killed["status"] == "killed"
    assert "sleep 300" not in run(throwaway, command="ps -eo args 2>/dev/null || ls /proc")["output"]


def test_a_throwaway_container_is_removed_and_a_persistent_one_is_reused(tmp_path: Path) -> None:
    profile = "t" + "".join(c for c in tmp_path.name.lower() if c.isalnum())[-20:]
    first = _context(tmp_path, "  container_persistent: true\n", session="one", profile=profile)
    assert first.home.profile.name == profile
    try:
        run(first, command="echo mark > /root/kept")
        ids = _containers(profile)
        assert len(ids) == 1
        first.state.close()
        second = _context(tmp_path, "  container_persistent: true\n", session="two", profile=profile)
        assert run(second, command="cat /root/kept")["output"] == "mark"
        assert _containers(profile) == ids
        second.state.close()
    finally:
        for cid in _containers(profile):
            subprocess.run(["docker", "rm", "-f", "-v", cid], capture_output=True, check=False)
    throwaway = _context(tmp_path, "  container_persistent: false\n", session="three", profile=profile + "x")
    run(throwaway, command="true")
    assert len(_containers(profile + "x")) == 1
    throwaway.state.close()
    assert _containers(profile + "x") == []


def test_mounting_the_work_directory_is_host_access(tmp_path: Path) -> None:
    ctx = _context(tmp_path, "  container_persistent: false\n  docker_mount_cwd_to_workspace: true\n")
    try:
        (ctx.cwd / "seen.txt").write_text("from host\n", encoding="utf-8")
        assert run(ctx, command="cat seen.txt")["output"] == "from host"
        assert not isolated(ctx.config, ctx.environ)
    finally:
        ctx.state.close()


CANARIES = {"OPENROUTER_API_KEY": "canary-or-docker-11", "ANTHROPIC_AUTH_TOKEN": "canary-ant-docker-12",
            "GITHUB_TOKEN": "canary-gh-docker-13", "SUDO_PASSWORD": "canary-sudo-docker-14"}


def test_no_credential_reaches_the_container_or_a_file(tmp_path: Path) -> None:
    """TS12 on docker: the session's credentials are in neither the container's environment (foreground and
    background), nor the docker client's argv as seen by `docker inspect`, nor any file under the test tree."""
    ctx = _context(tmp_path, "  container_persistent: false\n  docker_network: false\n")
    ctx = ToolContext(home=ctx.home, cwd=ctx.cwd, environ={**ctx.environ, **CANARIES}, config=ctx.config,
                      session_id=ctx.session_id, platform=ctx.platform, state=ctx.state)
    try:
        fg = run(ctx, command="export KEEP=1; env")["output"]
        again = run(ctx, command="echo $KEEP; env")["output"]
        sid = run(ctx, command="env", background=True)["session_id"]
        bg = json.loads(process_manage({"action": "wait", "session_id": sid, "timeout": 30}, ctx))["output"]
        ours = subprocess.run(["docker", "ps", "-q", "--filter", "label=hermes-agent=1"], capture_output=True,
                              text=True, check=True).stdout.split()
        inspected = subprocess.run(["docker", "inspect", *ours], capture_output=True, text=True, check=True).stdout
        assert '"Env"' in inspected and again.startswith("1") and "PATH=" in fg and "PATH=" in bg
        for text in (fg, again, bg, inspected):
            assert not [n for n, v in CANARIES.items() if v in text or f"{n}=" in text], text[:600]
        files = [p for p in tmp_path.rglob("*") if p.is_file() and not p.is_symlink()]
        assert not [p for p in files if any(v in p.read_bytes().decode("utf-8", "replace") for v in CANARIES.values())]
    finally:
        ctx.state.close()
