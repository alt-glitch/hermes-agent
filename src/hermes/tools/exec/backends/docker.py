"""docker: one long-lived container, reached with `docker exec` for every command.

The container carries `main`'s labels (`hermes-agent=1`, `hermes-task-id`, `hermes-profile`,
`hermes-egress`), so a later conversation (or a later Hermes) finds and reuses it. With
`container_persistent` (the default) the task id is `default` and the container outlives the
conversation; otherwise it belongs to the conversation and is removed when it closes.

With `proxy.enabled` the container is routed through the egress firewall (`hermes.tools.exec.egress.sandbox`):
its `hermes-egress` label is the posture's fingerprint (`main`'s, so a container is reused only under the same
proxy, tokens and CA), and settings that would bypass the proxy refuse the sandbox under `enforce_on_docker`.
Environment values travel in the docker client's environment with name-only `-e NAME` arguments, never in the
world-readable argv (`main` d10ef89ee5)."""

import hashlib
import json
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core import layout
from hermes.tools.exec import shell, spawn
from hermes.tools.exec.backends.contract import BackendDegraded, BackendError, BackendPaused, Capabilities, FileJobs
from hermes.tools.exec.egress import daemon, sandbox
from hermes.tools.exec.egress.state import ProxyState, read_mappings
from hermes.tools.exec.policy import docker_binary, docker_host_access

if TYPE_CHECKING:
    from hermes.tools.exec.environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

_REFUSED = ("No such container", "is not running", "no such container", "is paused")   # the daemon refusing an exec
_INSTALL_HINT = "Install Docker (or fix PATH) and retry, or run `hermes setup terminal` to switch to Local."
_ENVIRONMENT = "hermes-environment"   # `main`'s _ENVIRONMENT_LABEL_KEY: the image, mounts and home it was made with


class Docker(FileJobs):
    name = "docker"
    scratch = "/tmp"

    def __init__(self, binary: str, container: str, *, client_env: Mapping[str, str], forward: tuple[str, ...],
                 skill_env: Mapping[str, str], keep: bool, isolated: bool, home: str = "/root",
                 provision: Callable[[], str] | None = None) -> None:
        self._docker, self.container, self._env, self._forward, self._keep = binary, container, dict(client_env), \
            forward, keep
        self._skill_env = skill_env
        self._provision = provision     # finds this conversation's container again, or makes a new one
        self._revived, self._reviving = 0, threading.Lock()   # revivals so far; one revival at a time
        self.caps = Capabilities(isolated=isolated, host_files=False, pty=False, stdin=False)
        self.home = home

    def _exec(self, script: str, timeout: float, stop: Callable[[], bool], stdin: bytes | None) -> spawn.Finished:
        skills = dict(self._skill_env)
        env = {**self._env, **skills}
        names = dict.fromkeys((*self._forward, *skills))
        forwarded = [a for name in names if name in env for a in ("-e", name)]
        argv = [self._docker, "exec", *(["-i"] if stdin is not None else []), *forwarded, self.container,
                "bash", "-c", shell.under_deadline(script, timeout)]
        return spawn.run(argv, cwd="/", env=env, timeout=timeout + 5, stop=stop, stdin=stdin)

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        started, seen = time.monotonic(), self._revived
        done = self._exec(script, timeout, stop, stdin)
        if done.returncode in (125, 126, 127, 1) and any(g.encode() in done.output for g in _REFUSED):
            # The daemon may have refused the exec; its word on the container (`docker inspect`) decides, never the
            # output. Stopped or removed: the command never ran, so it runs once more in a restarted or new
            # container, and says so. Paused: it never ran, and the container is someone's to unpause. Running: a
            # command that printed those words itself is its own result. Another caller (a background job's poll)
            # may have revived it while this exec was refused.
            with self._reviving:
                if self._revived == seen:
                    state = self._state()
                    if state == "paused":
                        short = self.container[:12]
                        raise BackendPaused(f"the Docker container {short} is paused, so the command did not run. "
                                            f"Unpause it (docker unpause {short}) and run it again.")
                    if state == "running":
                        return done
                    self._revive()
                    self._revived += 1
            done = replace(self._exec(script, timeout, stop, stdin), recreated=True)
        if done.returncode == 124 and time.monotonic() - started >= timeout - 0.5:
            return replace(done, timed_out=True)
        return done

    def _revive(self) -> None:
        """Start the stopped container, else find or make this conversation's container again (`main`
        `_recreate_container`, a49a9d79b3). Raises `BackendDegraded` when neither works."""
        gone = self.container
        if _call([self._docker, "start", gone], self._env, 30)[0] == 0:
            return
        if self._provision is None:
            raise BackendDegraded(f"the Docker container {gone[:12]} is gone")
        try:
            self.container = self._provision()
        except BackendError as exc:
            raise BackendDegraded(f"the Docker container {gone[:12]} is gone and no new one could be made: "
                                  f"{exc}") from None

    def _state(self) -> str:
        """The daemon's word on the container (`docker inspect`: running, paused, exited, ...; "" when it has none),
        never a command's output."""
        code, out = _call([self._docker, "inspect", "-f", "{{.State.Status}}", self.container], self._env, 30)
        return out.strip() if code == 0 else ""

    def close(self) -> None:
        if not self._keep:
            _call([self._docker, "rm", "-f", "-v", self.container], self._env, 60)


def _call(argv: list[str], env: Mapping[str, str], timeout: float) -> tuple[int, str]:
    try:
        done = spawn.run(argv, cwd="/", env=env, timeout=timeout)
    except OSError as exc:
        return 127, str(exc)
    return done.returncode, done.output.decode("utf-8", "replace").strip()


def _label(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "-", value)[:63] or "default"


def _task(policy: TerminalPolicy, setup: Setup) -> str:
    return "default" if policy.container_persistent else _label(setup.conversation)


def _identity(policy: TerminalPolicy, setup: Setup) -> str:
    """The `hermes-profile` label: the profile, or for trusted profiles sharing one container the shared key's
    identity (`main` `_container_identity`: the key made label-safe, plus a digest so two keys never collide)."""
    if not (key := policy.docker_shared_container_key.strip()):
        return _label(setup.profile)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", key)[:63] or "unknown"
    return f"{safe[:50]}-{hashlib.sha256(key.encode()).hexdigest()[:12]}"


def _labels(policy: TerminalPolicy, setup: Setup, egress: sandbox.Plan, mounts: list[str]) -> list[tuple[str, str]]:
    """`main`'s labels. `hermes-environment` fingerprints the image, the mounts and the home (`main`
    `_reuse_environment_fingerprint`), so a container made under other settings is never reused: a volume added to
    `docker_volumes` reaches the next conversation's sandbox. A shared container has none: profiles sharing one
    take the first creator's settings, as in `main`."""
    labels = [("hermes-agent", "1"), ("hermes-task-id", _task(policy, setup)),
              ("hermes-profile", _identity(policy, setup)), (sandbox.LABEL, egress.label)]
    if policy.docker_shared_container_key.strip():
        return labels
    payload = json.dumps({"image": policy.docker_image, "mount_args": mounts,
                          "hermes_home": os.path.normcase(os.path.abspath(setup.home))},
                         sort_keys=True, separators=(",", ":"))
    return [*labels, (_ENVIRONMENT, hashlib.sha256(payload.encode()).hexdigest()[:24])]


def _mounts(policy: TerminalPolicy, setup: Setup) -> list[str]:
    """The container's `-v` arguments, in order; the directories Hermes owns among their sources are made first."""
    argv: list[str] = []
    if policy.container_persistent and not policy.docker_run_as_host_user:
        base = setup.home / "sandboxes" / "docker" / _task(policy, setup)
        for part, target in (("home", "/root"), ("workspace", "/workspace")):
            (base / part).mkdir(parents=True, exist_ok=True)
            if part == "home" or not policy.docker_mount_cwd_to_workspace:
                argv += ["-v", f"{base / part}:{target}"]
    if policy.docker_mount_cwd_to_workspace:
        argv += ["-v", f"{setup.host_cwd}:/workspace"]
    for volume in policy.docker_volumes:
        argv += ["-v", os.path.expanduser(volume) if volume.startswith("~") else volume]
    if (skills := setup.home / "skills").is_dir():
        argv += ["-v", f"{skills}:{layout.SANDBOX_HOME}/skills:ro"]
    for name in layout.SANDBOX_STAGING:   # what the agent is handed opens inside too (`environment.in_sandbox`)
        (staged := setup.home / name).mkdir(parents=True, exist_ok=True)
        argv += ["-v", f"{staged}:{layout.SANDBOX_HOME}/{name}:ro"]
    for host, rel in setup.credential_files:   # `terminal.credential_files` and the loaded skills' (`staging`)
        argv += ["-v", f"{host}:{layout.SANDBOX_HOME}/{rel}:ro"]
    return argv


def _egress(policy: TerminalPolicy, setup: Setup, forward: tuple[str, ...]) -> tuple[sandbox.Plan, dict[str, str]]:
    """The container's egress plan and its environment (docker_env merged with the plan); `BackendError` when
    the proxy is required and missing, half set up or bypassed by a setting."""
    if not policy.egress_enabled:
        return sandbox.OFF, dict(policy.docker_env)
    mappings = read_mappings(ProxyState.of(setup.home))
    try:
        plan = sandbox.plan(enabled=True, enforce=policy.egress_enforce,
                            status=daemon.status(setup.home, setup.environ), mappings=mappings)
        if plan.env:
            sandbox.check_forward_env(plan, forward)
            sandbox.check_docker_env(plan, dict(policy.docker_env), [m.real_env_name for m in mappings])
            sandbox.check_extra_args(plan, policy.docker_extra_args)
    except sandbox.Refused as refused:
        raise BackendError(str(refused)) from None
    return plan, sandbox.merge_env(dict(policy.docker_env), plan)


def _ready(binary: str, env: Mapping[str, str]) -> None:
    code, out = _call([binary, "version", "--format", "{{.Server.Version}}"], env, 10)
    if code == 124:
        raise BackendDegraded("Docker daemon is not responding. Ensure Docker is running and try again.")
    if code != 0:
        raise BackendDegraded("Docker command is available but 'docker version' failed. Check your Docker "
                              f"installation. ({out[-300:]})")


def _existing(binary: str, env: Mapping[str, str], labels: list[tuple[str, str]], policy: TerminalPolicy) -> str | None:
    filters = [a for k, v in labels for a in ("--filter", f"label={k}={v}")]
    code, out = _call([binary, "ps", "-a", *filters, "--format", "{{.ID}}\t{{.State}}"], env, 30)
    rows = [line.split("\t") for line in out.splitlines() if "\t" in line] if code == 0 else []
    rows.sort(key=lambda row: row[1] != "running")
    for cid, state in rows:
        mode = _call([binary, "inspect", "-f", "{{.HostConfig.NetworkMode}}|{{.Config.Image}}", cid], env, 30)[1]
        network, _, image = mode.partition("|")
        if (not policy.docker_network and network != "none") or image != policy.docker_image:
            _call([binary, "rm", "-f", "-v", cid], env, 60)
            continue
        if state == "running" or _call([binary, "start", cid], env, 60)[0] == 0:
            return cid
    return None


def _run_argv(binary: str, policy: TerminalPolicy, labels: list[tuple[str, str]], mounts: list[str], cwd: str,
              env: Mapping[str, str], egress: sandbox.Plan, container_env: Mapping[str, str]) -> list[str]:
    entry = _call([binary, "image", "inspect", policy.docker_image, "--format", "{{json .Config.Entrypoint}}"], env, 30)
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
    argv += ["--cpus", str(policy.container_cpu), "--memory", f"{policy.container_memory}m", "--pids-limit", "2048"]
    if policy.docker_shm_size not in ("", "0"):
        argv += ["--shm-size", policy.docker_shm_size]
    if not policy.docker_network:
        if bad := next((a for a in policy.docker_extra_args if a.startswith("--network") or a == "--net"), None):
            raise BackendError(f"terminal.docker_network is false (air-gapped) but terminal.docker_extra_args requests "
                               f"{bad}")
        argv.append("--network=none")
    argv += [*mounts, *egress.volumes, *egress.hosts]
    argv += [a for name in container_env for a in ("-e", name)]
    return [*argv, *policy.docker_extra_args, policy.docker_image, "sleep", "infinity"]


def create(policy: TerminalPolicy, setup: Setup) -> Docker:
    binary = docker_binary(setup.secrets, setup.which)
    if binary is None:
        raise BackendDegraded("Docker executable not found in PATH or known install locations. Install Docker and "
                              "ensure the 'docker' command is available.", _INSTALL_HINT)
    forward = tuple(dict.fromkeys((*policy.docker_forward_env, *policy.env_passthrough)))
    env = {**setup.environ, **{n: setup.secrets[n] for n in forward if n in setup.secrets}}
    _ready(binary, env)
    egress, container_env = _egress(policy, setup, forward)
    mounts = _mounts(policy, setup)
    labels = _labels(policy, setup, egress, mounts)
    cwd = "/workspace" if policy.docker_mount_cwd_to_workspace else "/root"

    def provision() -> str:
        """The labelled container (started if stopped), else a new one; always a new one when containers are not
        kept across processes (`docker_persist_across_processes: false`)."""
        if policy.docker_persist_across_processes and (found := _existing(binary, env, labels, policy)) is not None:
            return found
        argv = _run_argv(binary, policy, labels, mounts, cwd, env, egress, container_env)
        code, out = _call(argv, {**env, **container_env}, 600)
        if code != 0:
            raise BackendError(f"docker run failed: {out[-800:]}")
        return out.splitlines()[-1].strip()

    container = provision()
    Path(setup.scratch).mkdir(parents=True, exist_ok=True)
    return Docker(binary, container, client_env=env, forward=forward, skill_env=setup.skill_env,
                  keep=policy.container_persistent and policy.docker_persist_across_processes,
                  isolated=not docker_host_access(policy), provision=provision)
