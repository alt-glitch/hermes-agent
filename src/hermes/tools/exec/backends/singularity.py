"""singularity: an Apptainer (or Singularity) instance started once (`--containall --no-home
--writable-tmpfs`), commands through `<cli> exec instance://<name>`. The profile's skills are
bound read-only, as `main`'s catalog plugin binds them."""

import contextlib
import time
import uuid
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from hermes.core import units
from hermes.core.units import ByteCount, Seconds
from hermes.tools.exec import spawn
from hermes.tools.exec.backends.contract import (
    BackendError,
    Capabilities,
    FileJob,
    SandboxFile,
    fetch_through,
    put_through,
    run_recorded,
    scratch_dir,
)

if TYPE_CHECKING:
    from hermes.tools.exec.environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)


class Singularity:
    name = "singularity"
    caps = CAPS
    home = "/root"

    def __init__(self, cli: str, instance: str, env: Mapping[str, str]) -> None:
        self._cli, self.instance, self._env, self.scratch = cli, instance, dict(env), scratch_dir()

    def _client(self, wrapped: str, timeout: Seconds, stop: Callable[[], bool], stdin: bytes | None) -> spawn.Finished:
        # --cleanenv: the client's own environment (a host TMPDIR, HOME) must not leak into the instance
        argv = [self._cli, "exec", "--cleanenv", f"instance://{self.instance}", "bash", "-c", wrapped]
        return spawn.run(argv, cwd="/", env=self._env, timeout=units.seconds(timeout + 5), stop=stop, stdin=stdin)

    def run(self, script: str, *, cwd: str, timeout: Seconds, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        started = time.monotonic()
        done = run_recorded(self._client, self.scratch, script, timeout, stop, stdin)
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
        with contextlib.suppress(OSError):
            spawn.run([self._cli, "instance", "stop", self.instance], cwd="/", env=self._env, timeout=units.seconds(60))


def create(policy: TerminalPolicy, setup: Setup) -> Singularity:
    cli = setup.which("apptainer") or setup.which("singularity")
    if cli is None:
        raise BackendError("Neither 'apptainer' nor 'singularity' was found in PATH. Install Apptainer "
                           "(https://apptainer.org/docs/admin/main/installation.html) or Singularity and ensure the "
                           "CLI is available.")
    name = f"hermes_{uuid.uuid4().hex[:12]}"
    argv = [cli, "instance", "start", "--containall", "--no-home", "--writable-tmpfs"]
    if (skills := setup.home / "skills").is_dir():
        argv += ["--bind", f"{skills}:/root/.hermes/skills:ro"]
    if policy.container_memory > 0:
        argv += ["--memory", f"{policy.container_memory}M"]
    if policy.container_cpu > 0:
        argv += ["--cpus", str(policy.container_cpu)]
    done = spawn.run([*argv, policy.singularity_image, name], cwd="/", env=setup.environ, timeout=units.seconds(900))
    if done.returncode != 0:
        raise BackendError(f"{cli.rsplit('/', 1)[-1]} instance start failed: "
                           f"{done.output.decode('utf-8', 'replace').strip()[-800:]}")
    return Singularity(cli, name, setup.environ)
