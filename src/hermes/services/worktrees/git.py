"""Git plumbing for worktree maintenance. A Git instance is bound to one directory."""

import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path


class GitError(ValueError):
    """A failed probe is different from an empty or clean result."""


@dataclass(frozen=True, slots=True)
class Checkout:
    path: Path
    branch: str
    head: str
    locked: bool


@dataclass(frozen=True, slots=True)
class Git:
    path: Path
    env: Mapping[str, str]

    @classmethod
    def repository(cls, environ: Mapping[str, str], folder: str | None) -> Git:
        env = {k: v for k, v in environ.items() if not k.startswith("GIT_")}
        env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
        here = cls(Path(folder or ".").expanduser().resolve(), env)
        try:
            primary = here.checkouts()[0]
        except (GitError, IndexError, FileNotFoundError):
            raise GitError("Not inside a git repository (or pass --repo <path>).") from None
        return here.at(primary.path)

    def at(self, folder: Path) -> Git:
        git = replace(self, path=folder)
        # status itself may otherwise run repository-selected programs on the user's files.
        # Include per-worktree config. A failed config read aborts the probe.
        keys = git.text("config", "--null", "--name-only", "--list").split("\0")
        drivers = {name.rpartition(".")[0] for name in keys if name.startswith("filter.")}
        if not drivers:
            return git
        overrides = [(f"{name}.{option}", value) for name in drivers
                     for option, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))]
        env = dict(self.env)
        for i, (key, value) in enumerate(overrides):
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
        env["GIT_CONFIG_COUNT"] = str(len(overrides))
        return replace(git, env=env)

    def command(self, *args: str) -> list[str]:
        return ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false",
                "-c", "commit.gpgSign=false", "-c", "gc.auto=0", *args]

    def run(self, *args: str, data: bytes = b"") -> bytes:
        try:
            result = subprocess.run(self.command(*args), cwd=self.path, env=self.env,
                                    capture_output=True, input=data, timeout=60)
        except subprocess.TimeoutExpired as error:
            raise GitError(f"git {args[0]} timed out") from error
        if result.returncode:
            raise GitError(result.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
        return result.stdout

    def text(self, *args: str, data: bytes = b"") -> str:
        return os.fsdecode(self.run(*args, data=data)).removesuffix("\n")

    def checkouts(self) -> list[Checkout]:
        result = []
        for record in self.text("worktree", "list", "--porcelain", "-z").split("\0\0"):
            if record:
                fields = {key: value for line in record.split("\0") for key, _, value in (line.partition(" "),)}
                if "bare" in fields:
                    raise GitError("Cannot manage worktrees in a bare repository.")
                result.append(Checkout(Path(fields["worktree"]), fields.get("branch", "").removeprefix("refs/heads/"),
                                       fields["HEAD"], "locked" in fields))
        return result

    def refs(self, prefix: str, *args: str) -> dict[str, str]:
        refs = self.text("for-each-ref", "--format=%(refname) %(objectname)", *args, prefix)
        return {name.removeprefix(prefix): oid for line in refs.splitlines() for name, oid in (line.split(" "),)}
