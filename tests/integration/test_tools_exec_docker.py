"""The terminal and process_manage tools on the docker backend: a real daemon, a real container of
`debian:trixie-slim` (pulled once when missing). Skipped where docker or its daemon is absent."""

import hashlib
import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.waiting import until

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec import isolated
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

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


def _profile(prefix: str, tmp: Path) -> str:
    """A profile name no other test run on this host has: the docker daemon is shared, and containers are found by
    their profile label (two workers running one test under the same name each saw the other's container)."""
    return prefix + hashlib.sha256(str(tmp).encode()).hexdigest()[:16]


def _containers(profile: str) -> list[str]:
    out = subprocess.run(["docker", "ps", "-a", "-q", "--filter", "label=hermes-agent=1",
                          "--filter", f"label=hermes-profile={profile}"], capture_output=True, text=True, check=True)
    return out.stdout.split()


def _context(tmp: Path, yaml: str, session: str = "conv-a", profile: str | None = None,
             image: str = IMAGE) -> ToolContext:
    home_dir = tmp / "root" / "profiles" / profile if profile else tmp / "home"
    home_dir.mkdir(parents=True, exist_ok=True)
    (tmp / "work").mkdir(exist_ok=True)
    (home_dir / "config.yaml").write_text(f"terminal:\n  backend: docker\n  docker_image: {image}\n{yaml}",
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


def test_the_idle_reaper_keeps_the_conversations_files_in_docker_as_main_does(tmp_path: Path) -> None:
    """main's reaper with docker (probed through b.sh): the container is left running and the next command finds
    the directory the conversation was in, files and all, and a finished job's log. Here a persistent container is
    reaped the same way (closed, kept running, found again: a fresh shell); a throwaway one, which `close` removes,
    is not reaped at all, so its files stay too."""
    from hermes.tools.exec import environment

    profile = _profile("reap", tmp_path)
    kept = _context(tmp_path, "  container_persistent: true\n  docker_network: false\n", profile=profile)
    throwaway = _context(tmp_path / "t", "  container_persistent: false\n  docker_network: false\n")
    try:
        for ctx, reaped in ((kept, True), (throwaway, False)):
            made = run(ctx, command="mkdir -p /root/proj && cd /root/proj && export K=v && echo made")
            assert made["cwd"] == "/root/proj"
            sid = run(ctx, command="echo from-bg-job", background=True)["session_id"]
            waited = json.loads(process_manage({"action": "wait", "session_id": sid, "timeout": 30}, ctx))
            assert waited["status"] == "exited"
            assert environment.reap(ctx.state, time.monotonic() + 301) is reaped
            assert run(ctx, command='pwd; ls -d /root/proj 2>&1; echo "K=$K"') == {
                "output": f"/root/proj\n/root/proj\nK={'' if reaped else 'v'}", "exit_code": 0, "error": None}
            assert json.loads(process_manage({"action": "log", "session_id": sid}, ctx))["output"] == "from-bg-job"
    finally:
        kept.state.close()
        throwaway.state.close()
        for cid in _containers(profile):
            subprocess.run(["docker", "rm", "-f", "-v", cid], capture_output=True, check=False)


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
    profile = _profile("t", tmp_path)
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


def test_a_persistent_container_is_reused_only_with_the_same_image_and_mounts(tmp_path: Path) -> None:
    """Item 51 (`main` `_reuse_environment_fingerprint`, the `hermes-environment` label): a later conversation reuses
    the profile's persistent container only when its image, mounts and home are what the settings ask for now. With
    a volume added to `docker_volumes` the next command runs in a fresh container that has it (its /root kept: the
    persistent home is a mount), and the conversation after that reuses the fresh one."""
    profile = _profile("v", tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "note.txt").write_text("from the host\n")
    plain = "  container_persistent: true\n  docker_network: false\n"
    with_volume = plain + f"  docker_volumes: ['{shared}:/mnt/shared:ro']\n"
    try:
        first = _context(tmp_path, plain, session="one", profile=profile)
        run(first, command="echo mark > /root/kept")
        (old,) = _containers(profile)
        first.state.close()
        second = _context(tmp_path, with_volume, session="two", profile=profile)
        shown = run(second, command="cat /mnt/shared/note.txt /root/kept")
        assert shown["output"] == "from the host\nmark", shown
        new = [cid for cid in _containers(profile) if cid != old]
        assert len(new) == 1, _containers(profile)
        second.state.close()
        third = _context(tmp_path, with_volume, session="three", profile=profile)
        assert run(third, command="cat /mnt/shared/note.txt")["output"] == "from the host"
        assert sorted(_containers(profile)) == sorted([old, *new])
        third.state.close()
    finally:
        for cid in _containers(profile):
            subprocess.run(["docker", "rm", "-f", "-v", cid], capture_output=True, check=False)


def _labelled(key: str, value: str) -> list[str]:
    out = subprocess.run(["docker", "ps", "-a", "-q", "--filter", "label=hermes-agent=1", "--filter",
                          f"label={key}={value}"], capture_output=True, text=True, check=True)
    return out.stdout.split()


def test_profiles_with_one_shared_key_share_one_container(tmp_path: Path) -> None:
    """`terminal.docker_shared_container_key` (`main` #84671, `_container_identity`): trusted profiles that set the
    same key share one container (the first creator's settings), labelled with the key's identity instead of the
    profile; without the key each profile keeps its own."""
    key = "team-" + _profile("s", tmp_path)
    shared = f"  container_persistent: true\n  docker_network: false\n  docker_shared_container_key: {key}\n"
    first = _context(tmp_path / "a", shared, session="one", profile=_profile("a", tmp_path))
    second = _context(tmp_path / "b", shared, session="two", profile=_profile("b", tmp_path))
    try:
        run(first, command="echo from-a > /root/shared-mark")
        assert run(second, command="cat /root/shared-mark")["output"] == "from-a"
        identity = f"{key[:50]}-{hashlib.sha256(key.encode()).hexdigest()[:12]}"
        assert len(_labelled("hermes-profile", identity)) == 1
        assert _containers(_profile("a", tmp_path)) == _containers(_profile("b", tmp_path)) == []
    finally:
        first.state.close()
        second.state.close()
        for cid in _labelled("hermes-profile", f"{key[:50]}-{hashlib.sha256(key.encode()).hexdigest()[:12]}"):
            subprocess.run(["docker", "rm", "-f", "-v", cid], capture_output=True, check=False)


def test_without_persisting_across_processes_each_conversation_gets_its_own_container(tmp_path: Path) -> None:
    """`terminal.docker_persist_across_processes: false` (`main`'s opt-out of "one long-lived container shared across
    sessions"): a conversation never attaches to a container an earlier one left, and its own is removed when it
    closes."""
    profile = _profile("n", tmp_path)
    config = "  container_persistent: true\n  docker_network: false\n  docker_persist_across_processes: false\n"
    first = _context(tmp_path, config, session="one", profile=profile)
    try:
        run(first, command="true")
        (made,) = _containers(profile)
        first.state.close()
        assert _containers(profile) == []
        second = _context(tmp_path, config, session="two", profile=profile)
        run(second, command="true")
        assert _containers(profile) != [made] and len(_containers(profile)) == 1
        second.state.close()
        assert _containers(profile) == []
    finally:
        for cid in _containers(profile):
            subprocess.run(["docker", "rm", "-f", "-v", cid], capture_output=True, check=False)


def test_mounting_the_work_directory_is_host_access(tmp_path: Path) -> None:
    ctx = _context(tmp_path, "  container_persistent: false\n  docker_mount_cwd_to_workspace: true\n")
    try:
        (ctx.cwd / "seen.txt").write_text("from host\n", encoding="utf-8")
        assert run(ctx, command="cat seen.txt")["output"] == "from host"
        assert not isolated(ctx.config, ctx.environ)
    finally:
        ctx.state.close()


def test_skill_grant_reaches_an_existing_container(throwaway: ToolContext) -> None:
    from hermes.tools.exec.environment import grant

    assert run(throwaway, command='echo "${DEMO_SECRET-unset}"')["output"] == "unset"
    grant(throwaway.state, {"DEMO_SECRET": "synthetic-demo"})
    assert run(throwaway, command='echo "$DEMO_SECRET"')["output"] == "«redacted-secret»"


def test_a_process_whose_container_restarted_is_lost_not_running(tmp_path: Path) -> None:
    """Harness invariant 57: a restarted (or stopped) container takes its processes with it and writes no exit
    file; the next look ends it lost (main's words: `completion_reason: lost`, exit -1, as its `kill -0` poller
    ends it), never `running` forever with a completion promised that cannot come."""
    profile = _profile("l", tmp_path)
    ctx = _context(tmp_path, "  container_persistent: true\n  docker_network: false\n", profile=profile)
    try:
        sleeper = run(ctx, command="echo up; sleep 600", background=True)["session_id"]
        polled = until(lambda: (p := json.loads(process_manage({"action": "poll", "session_id": sleeper}, ctx)))
                       .get("output_preview", "").strip() == "up" and p, why="the process never printed")
        assert polled["status"] == "running"
        (container,) = _containers(profile)
        subprocess.run(["docker", "restart", "-t", "0", container], capture_output=True, check=True, timeout=60)
        waited = json.loads(process_manage({"action": "wait", "session_id": sleeper, "timeout": 30}, ctx))
        assert (waited["completion_reason"], waited["termination_source"], waited["exit_code"]) == \
            ("lost", "exit_unseen", -1)
    finally:
        ctx.state.close()
        for cid in _containers(profile):
            subprocess.run(["docker", "rm", "-f", cid], capture_output=True, check=False)


def test_a_command_that_prints_the_daemons_words_runs_once(throwaway: ToolContext) -> None:
    """Harness invariant 57: "is not running" in a command's own output, with exit 1, is that command's result; the
    container is judged gone by the daemon (`docker inspect`), not by output, so the command never runs twice."""
    done = run(throwaway, command="echo x >> /root/count; echo 'Error: container abc is not running'; exit 1")
    assert done["exit_code"] == 1 and "is not running" in done["output"]
    assert run(throwaway, command="wc -l < /root/count")["output"].strip() == "1"


@pytest.mark.parametrize("out_of_band", [["rm", "-f"], ["stop", "-t", "0"]], ids=["removed", "stopped"])
def test_a_container_gone_out_of_band_is_recreated_and_the_model_is_told_once(tmp_path: Path,
                                                                             out_of_band: list[str]) -> None:
    """Harness items 58 and 59. A container removed or stopped outside Hermes (an idle reaper, `docker prune`, a
    daemon restart) used to answer every later command `degraded ... is gone` for the rest of the conversation, or
    was restarted without a word. As `main` (`_recreate_container`, a49a9d79b3), the next command runs in a
    restarted or new container and its result carries `main`'s `environment_recreated` warning, once."""
    from hermes.tools.exec.terminal import RECREATED_NOTE

    profile = _profile("r", tmp_path)
    ctx = _context(tmp_path, "  container_persistent: true\n  docker_network: false\n", profile=profile)
    try:
        assert run(ctx, command="echo one")["output"] == "one"
        sleeper = run(ctx, command="sleep 600", background=True)["session_id"]
        (container,) = _containers(profile)
        subprocess.run(["docker", *out_of_band, container], capture_output=True, check=True, timeout=60)
        again = run(ctx, command="echo two")
        assert (again["output"], again["exit_code"], again.get("environment_recreated")) == ("two", 0, RECREATED_NOTE)
        assert list(again) == ["output", "exit_code", "error", "environment_recreated"]
        after = run(ctx, command="echo three")
        assert after["output"] == "three" and "environment_recreated" not in after
        waited = json.loads(process_manage({"action": "wait", "session_id": sleeper, "timeout": 30}, ctx))
        assert (waited["status"], waited["completion_reason"]) == ("exited", "lost"), waited   # never running on
    finally:
        ctx.state.close()
        for cid in _containers(profile):
            subprocess.run(["docker", "rm", "-f", cid], capture_output=True, check=False)


def test_a_paused_container_is_said_to_be_paused_not_a_failed_command(tmp_path: Path) -> None:
    """Harness item 57 (part 4): a container paused outside Hermes (`docker pause`) answers every exec with the
    daemon's "is paused, unpause the container before exec" and exit 1, which read as the command's own failure. The
    daemon's state (`docker inspect`) says it is paused: the command did not run, the result says so and how to go
    on, and the same container (its files) answers again once it is unpaused; nothing is recreated. A background
    process frozen with it is still running, not lost."""
    profile = _profile("p", tmp_path)
    ctx = _context(tmp_path, "  container_persistent: true\n  docker_network: false\n", profile=profile)
    try:
        assert run(ctx, command="echo kept > /root/mark; echo one")["output"] == "one"
        sleeper = run(ctx, command="sleep 600", background=True)["session_id"]
        (container,) = _containers(profile)
        subprocess.run(["docker", "pause", container], capture_output=True, check=True, timeout=60)
        for _ in range(4):   # more looks than a job that stops answering is given (FileJob: 3)
            frozen = json.loads(process_manage({"action": "poll", "session_id": sleeper}, ctx))
            assert frozen["status"] == "running", frozen
        refused = run(ctx, command="echo two")
        assert refused["exit_code"] == -1 and refused["status"] == "error", refused
        assert "is paused" in refused["error"] and "did not run" in refused["error"], refused
        assert f"docker unpause {container[:12]}" in refused["error"], refused
        subprocess.run(["docker", "unpause", container], capture_output=True, check=True, timeout=60)
        again = run(ctx, command="cat /root/mark")
        assert (again["output"], again["exit_code"], again.get("environment_recreated")) == ("kept", 0, None)
        assert _containers(profile) == [container]
        assert json.loads(process_manage({"action": "poll", "session_id": sleeper}, ctx))["status"] == "running"
    finally:
        ctx.state.close()
        for cid in _containers(profile):
            subprocess.run(["docker", "rm", "-f", cid], capture_output=True, check=False)


# The file tools run a Python worker inside the container; this repo's conformance image has python3 (build it with
# the ssh conformance suite); debian:trixie-slim has none.
PYTHON_IMAGE = "hermes-conformance-sshd:1"


@pytest.mark.skipif(subprocess.run(["docker", "image", "inspect", PYTHON_IMAGE], capture_output=True,
                                   check=False).returncode != 0 if _daemon() else True,
                    reason=f"{PYTHON_IMAGE} is not built here")
def test_files_handed_to_the_agent_open_inside_the_container(tmp_path: Path) -> None:
    """Harness items 51 and 56. An attachment the user dropped and a long command's saved whole output are files in
    the profile home; on docker, read_file of either path answered "File not found" (the path is a host path and
    nothing was mounted). As `main` (`_CACHE_DIRS`, #76577), the staged directories are mounted read-only into the
    container and the file tools open such a path there."""
    from hermes.tools.files.read import read_file

    ctx = _context(tmp_path, "  container_persistent: false\n  docker_network: false\n", image=PYTHON_IMAGE)
    try:
        note = Path(os.fspath(ctx.home)) / "attachments" / "a1" / "note.txt"
        note.parent.mkdir(parents=True)
        note.write_text("dropped by the user\n")
        assert "1|dropped by the user" in read_file({"path": str(note)}, ctx)
        long = run(ctx, command="seq 1 30000")
        assert long["output_total_chars"] > len(long["output"]), long.keys()
        page = json.loads(read_file({"path": long["full_output_path"], "offset": 29999, "limit": 2}, ctx))
        assert page["content"] == "29999|29999\n30000|30000", page
    finally:
        ctx.state.close()


def test_after_a_recreate_a_directory_that_went_with_the_container_does_not_strand_the_terminal(
        tmp_path: Path) -> None:
    """Harness item 58: the terminal had `cd`ed into a directory that lived only in the removed container (`/tmp`
    is a tmpfs there). The command after the recreate must run (in the container's default directory, saying so
    with main's recreate note), and so must every one after it."""
    profile = _profile("d", tmp_path)
    ctx = _context(tmp_path, "  container_persistent: true\n  docker_network: false\n", profile=profile)
    try:
        assert run(ctx, command="mkdir -p /tmp/gone && cd /tmp/gone")["cwd"] == "/tmp/gone"
        (container,) = _containers(profile)
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=True, timeout=60)
        again = run(ctx, command="echo two")
        assert (again["output"], again["exit_code"]) == ("two", 0), again
        assert "environment_recreated" in again
        assert run(ctx, command="echo three")["output"] == "three"
    finally:
        ctx.state.close()
        for cid in _containers(profile):
            subprocess.run(["docker", "rm", "-f", cid], capture_output=True, check=False)


def test_a_listed_credential_file_is_mounted_and_a_store_is_not(tmp_path: Path) -> None:
    """Item 51 (`main` terminal_backends/credential_files.py): `terminal.credential_files` mounts each listed file
    read-only at the same place under the container's `/root/.hermes`; a store the agent may not read is refused."""
    ctx = _context(tmp_path, "  container_persistent: false\n  docker_network: false\n"
                             "  credential_files: [secrets/svc.json, .env]\n")
    home = Path(os.fspath(ctx.home))
    (home / "secrets").mkdir()
    (home / "secrets" / "svc.json").write_text('{"svc": 1}')
    (home / ".env").write_text("OPENAI_API_KEY=sk-not-for-sandboxes\n")
    try:
        shown = run(ctx, command="cat /root/.hermes/secrets/svc.json; test -e /root/.hermes/.env && echo LEAKED; "
                                 "(echo x >> /root/.hermes/secrets/svc.json) 2>/dev/null || echo read-only")
        assert shown["output"] == '{"svc": 1}read-only', shown
    finally:
        ctx.state.close()
