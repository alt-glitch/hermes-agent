"""Preserve work owned by another process, a live task or a resumable subagent."""

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import psutil

from hermes.core.home import Home
from hermes.kanban.boards import Boards
from hermes.services.worktrees.git import Checkout
from hermes.store import worktree_pins


@dataclass(frozen=True, slots=True)
class Owners:
    tasks: set[Path]
    branches: set[str]
    subagents: set[Path]
    processes: dict[Path, int]

    def using(self, checkout: Checkout) -> tuple[str, str] | None:
        path = checkout.path
        if checkout.branch in self.branches or any(item.is_relative_to(path) for item in self.tasks):
            return "skip-kanban", "owned by kanban gc"
        if any(item.is_relative_to(path) for item in self.subagents):
            return "skip-resumable", "resumable subagent"
        if pid := self.processes.get(path):
            return "skip-live-process", f"in use by pid {pid}"
        return None


def _open_paths(paths: set[Path]) -> dict[Path, int]:
    hits = {}
    if not paths:
        return hits
    for process in psutil.process_iter():
        try:
            files = [process.cwd(), *(item.path for item in process.open_files())]
        except (psutil.Error, OSError):
            continue
        for filename in files:
            if filename:
                location = Path(filename)
                for folder in (location, *location.parents):
                    if folder in paths:
                        hits[folder] = process.pid
                        break
    return hits


def owners(home: Home, env: Mapping[str, str], paths: set[Path]) -> Owners:
    boards = Boards.at(home.root, env)
    databases = {boards.database(board.slug, explicit=True) for board in boards.listed(include_archived=False)}
    databases.add(boards.database("default", explicit=False))
    tasks: set[Path] = set()
    branches: set[str] = set()
    subagents: set[Path] = set()
    try:
        for db in databases:
            folders, names = worktree_pins.tasks(db)
            tasks.update(folders)
            branches.update(names)
        store = home.store
        profiles = {home.root, home.path, *(store.home(profile).path for profile in store.profiles())}
        for profile in profiles:
            subagents.update(worktree_pins.subagents(profile))
    except (sqlite3.Error, ValueError) as error:
        raise ValueError("Could not verify worktree ownership. No worktrees can be reclaimed.") from error
    return Owners(tasks, branches, subagents, _open_paths(paths))
