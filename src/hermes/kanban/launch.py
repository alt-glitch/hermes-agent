"""Start one detached process per card. The worker reads its start signal only after adoption."""

import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from hermes.core.config.store import ConfigStore
from hermes.core.config.views import KanbanSection
from hermes.core.home import Home, ProfileId, ProfileState
from hermes.core.owner import Background
from hermes.core.profiles.ownership import marker
from hermes.core.units import epoch_seconds
from hermes.kanban import workers, workspace
from hermes.kanban.boards import Board, Boards
from hermes.kanban.dispatcher import Worker
from hermes.store.kanban import Task
from hermes.store.kanban_writes import BoardWriter, Claim


class Local:
    def alive(self, worker: Worker) -> bool:
        return workers.still_running(worker.pid, worker.fingerprint)

    def stop(self, worker: Worker) -> None:
        workers.terminate(worker.pid, workers.host_prefix(), worker.fingerprint)


_HOST = frozenset(
    {
        "HOME",
        "USER",
        "LOGNAME",
        "PATH",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
        "TMPDIR",
        "TEMP",
        "TMP",
        "SHELL",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
)


def _check_launch(launcher: Home, target: Home) -> None:
    if owner := marker(launcher) or marker(target):
        raise ValueError(owner.message())


def environment(launcher: Home, target: Home, environ: Mapping[str, str]) -> dict[str, str]:
    """A different profile loads its own secrets. No launch-profile override or chat context travels with it."""
    _check_launch(launcher, target)
    if launcher.profile == target.profile:
        child = {
            k: v for k, v in environ.items() if not k.upper().startswith(("HERMES_", "GIT_", "PYTHON", "TERMINAL_"))
        }
    else:
        private = {k.upper() for k in ConfigStore(launcher.path).env().raw}
        child = {k: v for k, v in environ.items() if k.upper() in _HOST and k.upper() not in private}
    child.update(HERMES_HOME=str(target.path), HERMES_PROFILE=target.profile.name)
    return child


def _log(path: Path, settings: KanbanSection) -> BinaryIO:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    limit = settings.worker_log_rotate_bytes
    if path.is_symlink():
        raise ValueError("worker log cannot be a symlink")
    if limit > 0 and path.is_file() and path.stat().st_size >= limit:
        count = max(settings.worker_log_backup_count, 0)
        for index in range(count, 0, -1):
            prior = path if index == 1 else path.with_name(f"{path.name}.{index - 1}")
            if prior.is_file():
                prior.replace(path.with_name(f"{path.name}.{index}"))
        if count == 0:
            path.unlink()
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    return os.fdopen(os.open(path, flags, 0o600), "ab")


@dataclass(frozen=True, slots=True)
class Launch:
    home: Home
    boards: Boards
    board: Board
    writer: BoardWriter
    settings: KanbanSection
    explicit: bool
    failure_limit: int
    reapers: Background

    def spawn(self, task: Task, claim: Claim) -> Worker:
        profile = ProfileId.parse(task.assignee)
        if self.home.store.state(profile) is not ProfileState.LIVE:
            raise ValueError("assigned profile is no longer installed")
        target = self.home.store.home(profile)
        env = environment(self.home, target, self.boards.environ)
        slug = self.board.slug
        scratch = self.boards.workspaces(slug, explicit=self.explicit).absolute()
        path, branch = workspace.prepare(self.board, task, scratch, env)
        self.writer.workspace(claim, path, branch, epoch_seconds(time.time()))
        env.update(
            PYTHONPATH=str(Path(__file__).resolve().parents[2]),
            HERMES_KANBAN_HOME=str(self.boards.root.absolute()),
            HERMES_KANBAN_BOARD=slug,
            HERMES_KANBAN_DB=str(self.boards.database(slug, explicit=self.explicit).absolute()),
            HERMES_KANBAN_WORKSPACES_ROOT=str(scratch),
            HERMES_KANBAN_ATTACHMENTS_ROOT=str(self.boards.attachments(slug, explicit=self.explicit).absolute()),
            HERMES_KANBAN_TASK=claim.task,
            HERMES_KANBAN_RUN_ID=str(claim.run),
            HERMES_KANBAN_CLAIM_LOCK=claim.lock,
            HERMES_KANBAN_WORKSPACE=str(path),
            TERMINAL_CWD=str(path),
            HERMES_SESSION_SOURCE="kanban",
        )
        if task.goal_mode:
            env["HERMES_KANBAN_GOAL_MODE"] = "1"
            env["HERMES_KANBAN_GOAL_MAX_TURNS"] = str(task.goal_max_turns or 20)
        if task.tenant:
            env["HERMES_KANBAN_TENANT"] = task.tenant
        if branch:
            env["HERMES_KANBAN_BRANCH"] = branch
        payload = json.dumps({"run": claim.run, "skills": task.skills, "limit": self.failure_limit}).encode() + b"\n"
        _check_launch(self.home, target)
        with _log(self.boards.files(slug) / "logs" / f"{claim.task}.log", self.settings) as log:
            # Run the installed worker in this interpreter. -P keeps the untrusted task
            # directory off sys.path and the service module stays out of the dispatch process.
            child = subprocess.Popen(
                [sys.executable, "-P", "-u", "-m", "hermes.services.kanban.worker"],
                env=env,
                cwd=path,
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        assert child.stdin is not None
        pipe = child.stdin

        def activate() -> None:
            with pipe:
                _check_launch(self.home, target)
                pipe.write(payload)

        # A long-lived gateway reaps workers. A CLI exits without waiting for detached work.
        self.reapers.thread(str(claim.task), lambda _: child.wait())
        return Worker(child.pid, workers.fingerprint(child.pid), str(path), activate, pipe.close)
