"""Explicit, profile-scoped Command Center actions. There is no general shell command verb."""

import os
import secrets
import subprocess
import sys
from contextlib import ExitStack
from datetime import datetime
from typing import TYPE_CHECKING

from hermes.core import fs
from hermes.core.redact import Mode, Redactor
from hermes.core.units import Seconds, seconds
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.core.home import Home
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.MAINTENANCE_RUN)(run)
    handlers.add(m.MEMORY_RESET)(reset_memory)
    handlers.add(m.CURATOR_STATUS)(curator)
    handlers.add(m.CURATOR_PAUSE)(curator)
    handlers.add(m.CURATOR_RUN)(review)


def reset_memory(call: Call[Services], params: m.ResetMemory) -> m.Memory:

    from hermes.rpc.handlers.capabilities import _MEMORY_FILES, _memory

    home = call.services.home
    directory = home.path / "memories"
    if directory.is_symlink():
        raise Fail("conflict", "Cannot reset a linked memories folder.")
    paths = [directory / name for key, name in _MEMORY_FILES.items() if params.target in ("all", key)]
    try:
        if directory.is_dir():
            with ExitStack() as stack:
                for path in paths:
                    stack.enter_context(fs.FileLock.beside(path))
                for path in paths:
                    path.unlink(missing_ok=True)
    except fs.LockTimeout:
        raise Fail("busy", "The agent is writing its memory. Retry.") from None
    except OSError:
        raise Fail("conflict", "Unable to remove the selected memory files.") from None
    return _memory(home)


PERFORM_TIMEOUT = seconds(180)
"""How long a `hermes` subcommand run for a maintenance verb may take unless the verb says otherwise."""


def perform(home: Home, *args: str, timeout: Seconds = PERFORM_TIMEOUT, worker: bool = False,
            session: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """`hermes <args>` for *home*'s profile with no input, its output and errors together. *session*: the
    `HERMES_SESSION_*` values of the conversation that asked (a chat's slash command).

    A root-shaped home is pinned with `-p default`: a bare `hermes` under the root follows `<root>/active_profile`
    (`hermes profile use`), which would run the command for another profile (a profile's own home ignores it)."""
    pin = ["-p", "default"] if home.profile.is_default else []
    command = ["-m", "hermes.services.maintenance"] if worker else ["-m", "hermes.cli", *pin]
    env = {**os.environ, **(session or {}), "HERMES_HOME": str(home.path), "NO_COLOR": "1",
           "HERMES_NO_UPDATE_CHECK": "1"}
    return subprocess.run([sys.executable, "-I", *command, *args], env=env, check=False,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace", timeout=timeout)


def run(call: Call[Services], params: m.MaintenanceAction) -> m.MaintenanceResult:
    home = call.services.home
    path = None
    try:
        if params.action == "backup":
            if (home.path / "backups").is_symlink():
                raise Fail("conflict", "Refusing to write an archive through a linked backup folder.")
            stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
            prefix = "hermes-transfer" if params.routines_paused else "hermes-backup"
            path = home.mkdir("backups") / f"{prefix}-{stamp}-{secrets.token_hex(8)}.zip"
            options = ["--routines-paused"] if params.routines_paused else []
            process = perform(home, "backup", "--output", str(path), "--keep", "0", *options, timeout=seconds(1800))
        elif params.action == "doctor":
            process = perform(home, "doctor")
        elif params.action == "security_audit":
            process = perform(home, "security", "audit")
        else:
            if not params.consent:
                raise Fail("invalid_params", "Confirm before uploading a public debug summary.", path="$.consent")
            process = perform(home, "public-summary", "--consent", call.services.version, worker=True)
            if process.returncode:
                raise Fail("conflict", "Could not publish a diagnostic summary. Check your connection.") from None
            url = process.stdout.strip()
            return m.MaintenanceResult(output=url, success=True, url=url)
    except (subprocess.TimeoutExpired, OSError):
        raise Fail("conflict", "Could not finish the maintenance operation. Please retry.") from None
    output = Redactor().redact(process.stdout[-65536:], Mode(force=True, urls=True, egress=True))
    saved = str(path) if path and path.is_file() else None
    success = process.returncode == 0 and (path is None or saved is not None)
    return m.MaintenanceResult(output=output.strip(), success=success, path=saved)


def curator(call: Call[Services], params: m.Empty | m.CuratorPause) -> m.CuratorStatus:
    from hermes.core.config.views import CuratorSection
    from hermes.tools.knowledge.skills import curator as review_skills

    home = call.services.home
    try:
        config = config_files.store(home).load(lookup=config_files.environ(home).get)
        state = review_skills.state(home, paused=params.paused if isinstance(params, m.CuratorPause) else None)
    except (OSError, ValueError):
        raise Fail("conflict", "Could not read or update skills/.curator_state.") from None
    last = state.get("last_run_at")
    summary = state.get("last_run_summary")
    return m.CuratorStatus(enabled=config.view(CuratorSection).enabled, paused=bool(state.get("paused")),
                           last_run_at=last if isinstance(last, str) else None,
                           summary=summary if isinstance(summary, str) else None)


def review(call: Call[Services], params: m.Empty) -> m.CuratorStatus:
    from hermes.tools.knowledge.skills import curator as review_skills

    try:
        args = review_skills.worker_args(call.services.profile_owner)
        process = perform(call.services.home, *args, worker=True, timeout=seconds(900))
        call.services.profile_owner.check()
    except ValueError as error:
        raise Fail("conflict", str(error)) from None
    except (OSError, subprocess.TimeoutExpired):
        raise Fail("busy", "Could not finish the skill review. Please retry.") from None
    if process.returncode:
        raise Fail("conflict", "Could not review skills. Check the curator, cron and skill files.")
    config_files.changed(call.services, "skills")
    return curator(call, params)
