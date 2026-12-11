"""Starting a worker for a claim: the assignment it carries, the environment it runs in, and the process.

The dispatcher starts the worker supervisor (`python -m hermes.services.kanban.worker`) detached, with the
claim in its environment (`main`'s `HERMES_KANBAN_*` variables, so the agent's kanban tools find their
task, run and lock) and its output in the board's `logs/<task>.log`. The environment is the assignee's:
`HERMES_HOME` is the assignee profile's home, so the agent reads that profile's config and `.env`; when
the assignee is not the dispatcher's own profile, the dispatcher's secret-shaped variables are left out
(`main`'s scrub for a routed home: one profile's keys never reach another's worker).
"""

import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hermes.core.ids import TaskId, task_id
from hermes.core.units import Seconds, seconds
from hermes.services.kanban.dispatcher import Worker
from hermes.services.kanban.workers import fingerprint
from hermes.store.kanban import Task
from hermes.store.kanban_transaction import Claim
from hermes.store.kanban_workflow import ClaimLock, RunId

# Variables a worker inherits only from its own profile: anything that looks like a credential.
SECRET: Final = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|COOKIE|AUTH)", re.IGNORECASE)
# A conversation's routing, mirrored into the environment by a gateway turn: never a worker's.
SESSION: Final = re.compile(r"^HERMES_(SESSION|CRON_AUTO_DELIVER)_")
DROPPED: Final = frozenset({"HERMES_TUI", "HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_KANBAN_HOME"})


class WorkerRefused(OSError):
    """The worker cannot start (no such profile, a workspace this build cannot make): a spawn failure."""


@dataclass(frozen=True, slots=True)
class Assignment:
    """What a worker is told: its claim, its board and where to work."""

    task: TaskId
    run: RunId
    lock: ClaimLock
    board: str
    database: Path
    workspace: Path
    log: Path
    profile: str
    ttl: Seconds
    goal_turns: int | None = None  # set: goal mode, with this many turns at most (0: the default)
    agent: tuple[str, ...] = ()  # the agent command; () is the assignee's `hermes ... chat -q` (`worker.agent_argv`)

    def environ(self) -> dict[str, str]:
        out = {
            "HERMES_KANBAN_TASK": self.task,
            "HERMES_KANBAN_RUN_ID": str(self.run),
            "HERMES_KANBAN_CLAIM_LOCK": self.lock,
            "HERMES_KANBAN_BOARD": self.board,
            "HERMES_KANBAN_DB": str(self.database),
            "HERMES_KANBAN_WORKSPACE": str(self.workspace),
            "HERMES_KANBAN_LOG": str(self.log),
            "HERMES_KANBAN_CLAIM_TTL": str(int(self.ttl)),
            "HERMES_PROFILE": self.profile,
        }
        if self.agent:
            out["HERMES_KANBAN_AGENT_ARGV"] = json.dumps(list(self.agent))
        if self.goal_turns is not None:
            out["HERMES_KANBAN_GOAL_MODE"] = "1"
            if self.goal_turns:
                out["HERMES_KANBAN_GOAL_MAX_TURNS"] = str(self.goal_turns)
        return out

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> Assignment:
        """The worker's side of `environ()`; raises `ValueError` naming the first missing or bad value."""

        def need(name: str) -> str:
            value = environ.get(name, "").strip()
            if not value:
                raise ValueError(f"{name} is not set")
            return value

        goal = environ.get("HERMES_KANBAN_GOAL_MODE") == "1"
        agent = json.loads(environ.get("HERMES_KANBAN_AGENT_ARGV") or "[]")
        if not isinstance(agent, list) or not all(isinstance(a, str) for a in agent):
            raise ValueError("HERMES_KANBAN_AGENT_ARGV is not a list of strings")
        turns = environ.get("HERMES_KANBAN_GOAL_MAX_TURNS", "").strip()
        return cls(
            task_id(need("HERMES_KANBAN_TASK")),
            RunId(int(need("HERMES_KANBAN_RUN_ID"))),
            ClaimLock(need("HERMES_KANBAN_CLAIM_LOCK")),
            need("HERMES_KANBAN_BOARD"),
            Path(need("HERMES_KANBAN_DB")),
            Path(need("HERMES_KANBAN_WORKSPACE")),
            Path(need("HERMES_KANBAN_LOG")),
            need("HERMES_PROFILE"),
            seconds(int(need("HERMES_KANBAN_CLAIM_TTL"))),
            (int(turns) if turns.isdigit() else 0) if goal else None,
            tuple(agent),
        )


def worker_environ(
    base: Mapping[str, str], assignment: Assignment, profile_home: Path, *, own_profile: bool
) -> dict[str, str]:
    """The dispatcher's environment made the assignee's: its home, the claim, the session source; another
    profile's worker gets none of the dispatcher's secret-shaped variables."""
    out = {
        k: v
        for k, v in base.items()
        if not SESSION.match(k)
        and k not in DROPPED
        and not k.startswith("HERMES_KANBAN_")
        and (own_profile or not SECRET.search(k))
    }
    out.update(assignment.environ())
    out["HERMES_HOME"] = str(profile_home)
    out["HERMES_SESSION_SOURCE"] = "kanban"
    if assignment.workspace.is_absolute() and assignment.workspace.is_dir():
        out["TERMINAL_CWD"] = str(assignment.workspace)
    return out


def workspace_for(task: Task, scratch_root: Path) -> Path:
    """Where the worker runs: a scratch directory per task, or the task's own directory. Raises
    `WorkerRefused` for a workspace this build cannot make yet (a git worktree)."""
    match task.workspace_kind:
        case "dir" if task.workspace_path:
            path = Path(task.workspace_path).expanduser()
            if not path.is_dir():
                raise WorkerRefused(f"workspace {path} does not exist")
            return path
        case "worktree":
            raise WorkerRefused("git worktree workspaces are not in this build yet")
        case _:
            path = scratch_root / task.id
            path.mkdir(parents=True, exist_ok=True)
            return path


@dataclass(frozen=True, slots=True)
class ProcessSpawner:
    """Starts the worker supervisor for each claim of one board (the dispatcher's `Spawner`)."""

    board: str
    database: Path
    scratch: Path
    logs: Path
    environ: Mapping[str, str]
    home_of: Mapping[str, Path]  # live profile name -> its home
    own_profile: str
    ttl: Seconds
    python: str = sys.executable
    agent: tuple[str, ...] = ()  # a stand-in agent command for the whole board (tests); () is the real one

    def spawn(self, task: Task, claim: Claim) -> Worker:
        profile = (task.assignee or "").strip().lower()
        home = self.home_of.get(profile)
        if home is None:
            raise WorkerRefused(f"profile {task.assignee!r} does not exist")
        assignment = Assignment(
            claim.task,
            claim.run,
            claim.lock,
            self.board,
            self.database,
            workspace_for(task, self.scratch),
            self.logs / f"{task.id}.log",
            profile,
            self.ttl,
            (task.goal_max_turns or 0) if task.goal_mode else None,
            self.agent,
        )
        env = worker_environ(self.environ, assignment, home, own_profile=profile == self.own_profile)
        self.logs.mkdir(parents=True, exist_ok=True)
        with assignment.log.open("ab") as log:
            process = subprocess.Popen(
                [self.python, "-m", "hermes.services.kanban.worker"],
                cwd=assignment.workspace,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # the worker outlives the dispatcher, by design
            )
        return Worker(process.pid, fingerprint(process.pid), str(assignment.workspace))


def live_profiles(root: Path) -> dict[str, Path]:
    """Every live profile of the root and its home (`default` is the root itself)."""
    found = {"default": root}
    try:
        for entry in (root / "profiles").iterdir():
            if entry.is_dir() and (entry / "config.yaml").is_file():
                found[entry.name] = entry
    except OSError:
        pass
    return found


def own_profile(environ: Mapping[str, str], home: Path, root: Path) -> str:
    """The profile the dispatcher itself runs as."""
    named = environ.get("HERMES_PROFILE", "").strip().lower()
    if named:
        return named
    return "default" if os.path.realpath(home) == os.path.realpath(root) else home.name


__all__ = [
    "Assignment",
    "ProcessSpawner",
    "WorkerRefused",
    "live_profiles",
    "own_profile",
    "worker_environ",
    "workspace_for",
]
