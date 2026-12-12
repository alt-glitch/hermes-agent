"""Prepare the gateway home from Nix's non-secret plan, then optionally exec the launchd command."""

import json
import os
import re
import stat
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from dotenv.parser import parse_stream

from hermes.core import fs
from hermes.core.config.yaml import Document


@contextmanager
def _destination(home: int, relative: str) -> Generator[Path]:
    """Keep the parent pinned through creation, validation and publish, even when renamed."""
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("expected a relative path inside the Hermes home")
    original = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fchdir(home)
        for part in parts[:-1]:
            Path(part).mkdir(mode=0o700, exist_ok=True)
            directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchdir(directory)
            finally:
                os.close(directory)
        yield Path(parts[-1])
    finally:
        os.fchdir(original)
        os.close(original)


def _version(path: Path) -> tuple[int, ...] | None:
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
        raise ValueError("expected a regular, unlinked destination")
    return entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns


def _merge(document: Document, settings: dict[str, Any], parent: tuple[str, ...] = ()) -> None:
    for key, value in settings.items():
        path = (*parent, key)
        if isinstance(value, dict) and isinstance(document.get(path), dict):
            _merge(document, value, path)
        else:
            document.set(path, value)


def _write(path: Path, data: bytes | dict[str, Any]) -> None:
    before = _version(path)
    if isinstance(data, dict):
        text = ""
        if before:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                if _version(path) != before or not os.path.samestat(path.lstat(), os.fstat(stream.fileno())):
                    raise ValueError("configuration changed during startup")
                text = stream.read().decode("utf-8")
        document = Document(text)
        _merge(document, data)
        data = document.text.encode("utf-8")

    def unchanged() -> None:
        if _version(path) != before:
            raise ValueError("destination changed during startup")

    fs.atomic_write(path, data, mode=0o640, follow_symlinks=False, before_replace=unchanged,
                    create_only=before is None)


def _environment(files: list[str]) -> dict[str, str]:
    """Read assignments as data, including literal dollar signs. Never shell-source a secret."""
    env = dict(os.environ)
    for source in files:
        with Path(source).open(encoding="utf-8-sig") as file:
            for row in parse_stream(file):
                invalid = row.key is not None and (
                    row.value is None or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", row.key)
                )
                if row.error or invalid:
                    raise ValueError("invalid gateway environment assignment")
                if row.key and row.value is not None:
                    env[row.key] = row.value
    return env


def prepare(plan: dict[str, Any], home: Path, command: list[str]) -> None:
    env = _environment(plan["environmentFiles"]) if command else dict(os.environ)
    if managed := plan.get("managedSystem"):
        # The Nix module owns both the configuration destination and the process
        # reading it. Reject a conflicting service environment before any writes.
        if (Path(env.get("HERMES_HOME", str(home))) != home
                or env.get("HERMES_MANAGED", managed) != managed):
            raise ValueError("inconsistent managed profile")
        env.update(HERMES_HOME=str(home), HERMES_MANAGED=managed)
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    # A configured home may itself be linked. Resolve it once and pin it for all writes.
    root = os.open(home.resolve(strict=True), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if plan["configFile"] or plan["settings"]:
            settings = Path(plan["configFile"]).read_bytes() if plan["configFile"] else plan["settings"]
            with _destination(root, "config.yaml") as path:
                _write(path, settings)
        for name, source in plan["documents"].items():
            data = Path(source).read_bytes()
            with _destination(root, name) as path:
                _write(path, data)
    finally:
        os.close(root)
    if command:
        os.execve(command[0], command, env)


if __name__ == "__main__":
    try:
        prepare(json.loads(Path(sys.argv[1]).read_bytes()), Path(sys.argv[2]), sys.argv[3:])
    except (OSError, ValueError) as error:
        # YAML and environment parser errors may include complete lines with credentials.
        sys.exit(f"Hermes could not prepare its configuration ({type(error).__name__}). Check the home and inputs.")
