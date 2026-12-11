"""docker: one long-lived container, reached with `docker exec` for every command.

The container carries `main`'s labels (`hermes-agent=1`, `hermes-task-id`, `hermes-profile`,
`hermes-egress`), so a later conversation (or a later Hermes) finds and reuses it. With
`container_persistent` (the default) the task id is `default` and the container outlives the
conversation; otherwise it belongs to the conversation and is removed when it closes."""

import os
import re
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core import units
from hermes.core.units import ByteCount, Seconds
from hermes.tools.exec import shell, spawn
from hermes.tools.exec.backends.contract import (
    BackendDegraded,
    BackendError,
    Capabilities,
    FileJob,
    SandboxFile,
    fetch_through,
    put_through,
    run_recorded,
    scratch_dir,
)
from hermes.tools.exec.policy import docker_binary, docker_host_access

if TYPE_CHECKING:
    from hermes.tools.exec.environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

_GONE = ("No such container", "is not running", "no such container")
_INSTALL_HINT = "Install Docker (or fix PATH) and retry, or run `hermes setup terminal` to switch to Local."


class Docker:
    name = "docker"

    def __init__(self, binary: str, container: str, *, client_env: Mapping[str, str], forward: tuple[str, ...],
                 keep: bool, isolated: bool, home: str = "/root") -> None:
        self._docker, self.container, self._env, self._forward, self._keep = binary, container, dict(client_env), \
            forward, keep
        self.caps = Capabilities(isolated=isolated, host_files=False, pty=False, stdin=False)
        self.home, self.scratch = home, scratch_dir()

    def _client(self, wrapped: str, timeout: Seconds, stop: Callable[[], bool], stdin: bytes | None) -> spawn.Finished:
        forwarded = [a for name in self._forward if name in self._env for a in ("-e", name)]
        # stderr folded into stdout inside the container: `docker exec` relays the two apart, so read back on
        # one pipe here their order is a race ("echo a; echo b >&2" came back "b\na"; main's does too)
        argv = [self._docker, "exec", *(["-i"] if stdin is not None else []), *forwarded, self.container,
                "bash", "-c", shell.both(wrapped)]
        return spawn.run(argv, cwd="/", env=self._env, timeout=units.seconds(timeout + 5), stop=stop, stdin=stdin)

    def _exec(self, script: str, timeout: Seconds, stop: Callable[[], bool], stdin: bytes | None) -> spawn.Finished:
        return run_recorded(self._client, self.scratch, script, timeout, stop, stdin)

    def run(self, script: str, *, cwd: str, timeout: Seconds, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        started = time.monotonic()
        done = self._exec(script, timeout, stop, stdin)
        if done.returncode in (125, 126, 127, 1) and any(g.encode() in done.output for g in _GONE):
            if _call([self._docker, "start", self.container], self._env, units.seconds(30))[0] != 0:
                raise BackendDegraded(f"the Docker container {self.container[:12]} is gone")
            done = self._exec(script, timeout, stop, stdin)
        if done.returncode == 124 and time.monotonic() - started >= timeout - 0.5:
            return spawn.Finished(done.output, done.stderr, 124, timed_out=True)
        return done

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def put(self, data: bytes, path: SandboxFile) -> None:
        put_through(self, data, path)

    def fetch(self, path: SandboxFile, max_bytes: ByteCount) -> bytes:
        return fetch_through(self, path, max_bytes)

    def close(self) -> None:
        if not self._keep:
            _call([self._docker, "rm", "-f", "-v", self.container], self._env, units.seconds(60))


def _call(argv: list[str], env: Mapping[str, str], timeout: Seconds) -> tuple[int, str]:
    try:
        done = spawn.run(argv, cwd="/", env=env, timeout=timeout)
    except OSError as exc:
        return 127, str(exc)
    return done.returncode, done.output.decode("utf-8", "replace").strip()


def _label(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "-", value)[:63] or "default"


def _labels(policy: TerminalPolicy, setup: Setup) -> list[tuple[str, str]]:
    task = "default" if policy.container_persistent else _label(setup.conversation)
    return [("hermes-agent", "1"), ("hermes-task-id", task), ("hermes-profile", _label(setup.profile)),
            ("hermes-egress", "off")]


def _ready(binary: str, env: Mapping[str, str]) -> None:
    code, out = _call([binary, "version", "--format", "{{.Server.Version}}"], env, units.seconds(10))
    if code == 124:
        raise BackendDegraded("Docker daemon is not responding. Ensure Docker is running and try again.")
    if code != 0:
        raise BackendDegraded("Docker command is available but 'docker version' failed. Check your Docker "
                              f"installation. ({out[-300:]})")


def _existing(binary: str, env: Mapping[str, str], labels: list[tuple[str, str]], policy: TerminalPolicy) -> str | None:
    filters = [a for k, v in labels for a in ("--filter", f"label={k}={v}")]
    code, out = _call([binary, "ps", "-a", *filters, "--format", "{{.ID}}\t{{.State}}"], env, units.seconds(30))
    rows = [line.split("\t") for line in out.splitlines() if "\t" in line] if code == 0 else []
    rows.sort(key=lambda row: row[1] != "running")
    for cid, state in rows:
        mode = _call([binary, "inspect", "-f", "{{.HostConfig.NetworkMode}}|{{.Config.Image}}", cid], env,
                     units.seconds(30))[1]
        network, _, image = mode.partition("|")
        if (not policy.docker_network and network != "none") or image != policy.docker_image:
            _call([binary, "rm", "-f", "-v", cid], env, units.seconds(60))
            continue
        if state == "running" or _call([binary, "start", cid], env, units.seconds(60))[0] == 0:
            return cid
    return None


def _run_argv(binary: str, policy: TerminalPolicy, setup: Setup, labels: list[tuple[str, str]], cwd: str,
              env: Mapping[str, str]) -> list[str]:
    entry = _call([binary, "image", "inspect", policy.docker_image, "--format", "{{json .Config.Entrypoint}}"], env,
                  units.seconds(30))
    s6 = entry[0] == 0 and '"/init"' in entry[1]
    argv = [binary, "run", "-d", *([] if s6 or policy.docker_snap_compat else ["--init"]),
            "--name", f"hermes-{uuid.uuid4().hex[:8]}", *[a for k, v in labels for a in ("--label", f"{k}={v}")],
            "-w", cwd, "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE", "--cap-add", "CHOWN", "--cap-add", "FOWNER",
            "--tmpfs", "/tmp:rw,nosuid,size=512m", "--tmpfs", "/var/tmp:rw,noexec,nosuid,size=256m",
            *([] if policy.docker_snap_compat else ["--security-opt", "no-new-privileges"])]
    if policy.docker_run_as_host_user and hasattr(os, "getuid"):
        argv += ["--user", f"{os.getuid()}:{os.getgid()}", "--tmpfs", "/home:rw,exec,size=1g",
                 "--tmpfs", "/root:rw,exec,size=1g"]
    else:
        argv += ["--cap-add", "SETUID", "--cap-add", "SETGID"]
    if policy.container_persistent and not policy.docker_run_as_host_user:
        base = setup.home / "sandboxes" / "docker" / labels[1][1]
        for part, target in (("home", "/root"), ("workspace", "/workspace")):
            (base / part).mkdir(parents=True, exist_ok=True)
            if part == "home" or not policy.docker_mount_cwd_to_workspace:
                argv += ["-v", f"{base / part}:{target}"]
    argv += ["--cpus", str(policy.container_cpu), "--memory", f"{policy.container_memory}m", "--pids-limit", "2048"]
    if policy.docker_shm_size not in ("", "0"):
        argv += ["--shm-size", policy.docker_shm_size]
    if not policy.docker_network:
        if bad := next((a for a in policy.docker_extra_args if a.startswith("--network") or a == "--net"), None):
            raise BackendError(f"terminal.docker_network is false (air-gapped) but terminal.docker_extra_args requests "
                               f"{bad}")
        argv.append("--network=none")
    if policy.docker_mount_cwd_to_workspace:
        argv += ["-v", f"{setup.host_cwd}:/workspace"]
    for volume in policy.docker_volumes:
        argv += ["-v", os.path.expanduser(volume) if volume.startswith("~") else volume]
    if (skills := setup.home / "skills").is_dir():
        argv += ["-v", f"{skills}:/root/.hermes/skills:ro"]
    argv += [a for k, v in policy.docker_env for a in ("-e", f"{k}={v}")]
    return [*argv, *policy.docker_extra_args, policy.docker_image, "sleep", "infinity"]


def create(policy: TerminalPolicy, setup: Setup) -> Docker:
    binary = docker_binary(setup.secrets, setup.which)
    if binary is None:
        raise BackendDegraded("Docker executable not found in PATH or known install locations. Install Docker and "
                              "ensure the 'docker' command is available.", _INSTALL_HINT)
    forward = tuple(dict.fromkeys((*policy.docker_forward_env, *policy.env_passthrough)))
    env = {**setup.environ, **{n: setup.secrets[n] for n in forward if n in setup.secrets}}
    _ready(binary, env)
    labels = _labels(policy, setup)
    cwd = "/workspace" if policy.docker_mount_cwd_to_workspace else "/root"
    container = _existing(binary, env, labels, policy)
    if container is None:
        code, out = _call(_run_argv(binary, policy, setup, labels, cwd, env), env, units.seconds(600))
        if code != 0:
            raise BackendError(f"docker run failed: {out[-800:]}")
        container = out.splitlines()[-1].strip()
    Path(setup.scratch).mkdir(parents=True, exist_ok=True)
    return Docker(binary, container, client_env=env, forward=forward, keep=policy.container_persistent,
                  isolated=not docker_host_access(policy))
