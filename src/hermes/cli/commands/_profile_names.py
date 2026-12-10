"""What every `hermes profile` verb shares: reading a name the user typed (with the old wording of
each refusal), the refusals for a missing or half-deleted profile, and the `~/.local/bin` wrapper
scripts that make an alias run `hermes -p <profile>`."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.core import home as homes
from hermes.core import paths

# The `hermes` subcommands an alias may not shadow (the old fixed list, a user-visible rule).
SUBCOMMANDS = frozenset({
    "chat", "model", "gateway", "setup", "whatsapp", "login", "logout", "status", "cron", "doctor", "dump",
    "config", "pairing", "skills", "tools", "mcp", "connectors", "sessions", "insights", "version", "update",
    "uninstall", "profile", "plugins", "acp",
})
_WRAPPER_HEAD = 8192  # characters: real wrappers carry `hermes -p` near the top; ~/.local/bin holds big binaries


class Refused(Exception):
    """A verb refuses: *message* is printed as is; *stream* is where the old command printed it."""

    def __init__(self, message: str, *, code: int = 1, stderr: bool = False) -> None:
        super().__init__(message)
        self.message, self.code, self.stderr = message, code, stderr

    def report(self) -> int:
        (sys.stderr if self.stderr else sys.stdout).write(self.message + "\n")
        return self.code


def canonical(raw: str) -> str:
    """The name as the old code keyed it: stripped, lowercased, `default` in any case. A blank name
    is refused here; validity is the caller's question."""
    text = raw.strip()
    if not text:
        raise homes.InvalidProfileName(raw, "profile name cannot be empty")
    return "default" if text.casefold() == "default" else text.lower()


def parse(raw: str, *, reserved_ok: bool = False) -> homes.ProfileId:
    """A profile id from user text, refusing as the old validator did: the canonical spelling is the
    one quoted, and a reserved name is refused unless *reserved_ok* (an old `profiles/hermes` must
    stay reachable for reading)."""
    canon = canonical(raw)
    if canon != "default" and not homes.PROFILE_ID_RE.fullmatch(canon):
        raise homes.InvalidProfileName(canon)
    if canon != "default" and canon in homes.RESERVED_NAMES and not reserved_ok:
        raise homes.InvalidProfileName(canon, f"Profile name {canon!r} is reserved — it collides with either the "
                                       "Hermes installation itself or a common system binary.  Pick a different name.")
    return homes.ProfileId(canon)


def half_deleted(store: homes.ProfileStore, profile: homes.ProfileId) -> str | None:
    """The refusal for a profile whose delete did not finish, else None."""
    if profile.is_default or store.state(profile) is not homes.ProfileState.DELETE_INCOMPLETE:
        return None
    return homes.delete_incomplete_message(profile, store.profiles_dir / profile.name)


def missing(store: homes.ProfileStore, profile: homes.ProfileId) -> str:
    return half_deleted(store, profile) or (
        f"Profile '{profile}' does not exist. Create it with: hermes profile create {profile}")


def unknown(profile: homes.ProfileId) -> str:
    """For a verb on a name that matches no profile directory at all (likely a typo)."""
    return f"No profile named '{profile}'. See your profiles with: hermes profile list"


def is_live(store: homes.ProfileStore, profile: homes.ProfileId) -> bool:
    return profile.is_default or store.state(profile) is homes.ProfileState.LIVE


# --- wrapper scripts --------------------------------------------------------------------------------


def wrapper_dir(environ: Mapping[str, str]) -> Path:
    return Path(paths.user_home(environ) or os.path.expanduser("~")) / ".local" / "bin"


def wrapper_path(environ: Mapping[str, str], alias: str) -> Path:
    return wrapper_dir(environ) / (f"{alias}.bat" if sys.platform == "win32" else alias)


def is_wrapper(path: Path) -> bool:
    """*path* reads as a Hermes wrapper: `hermes -p` near its top."""
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return "hermes -p" in handle.read(_WRAPPER_HEAD)
    except (OSError, UnicodeDecodeError):
        return False


def our_wrapper(environ: Mapping[str, str], alias: str) -> Path | None:
    candidates = [wrapper_path(environ, alias)]
    if sys.platform == "win32":
        candidates.append(wrapper_dir(environ) / alias)  # written before wrappers carried .bat
    return next((p for p in candidates if is_wrapper(p)), None)


def alias_map(environ: Mapping[str, str]) -> dict[str, str]:
    """{profile: alias} from the `hermes -p <profile>` wrappers; a custom alias (file name other
    than the profile) wins over the profile-named one."""
    found: dict[str, str] = {}
    try:
        entries = sorted(wrapper_dir(environ).iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.is_file() or (entry.suffix and not (sys.platform == "win32" and entry.suffix == ".bat")):
            continue
        try:
            with open(entry, encoding="utf-8-sig", errors="strict") as handle:
                head = handle.read(_WRAPPER_HEAD)
        except (OSError, UnicodeDecodeError):  # a binary on PATH, not a wrapper
            continue
        _, hit, rest = head.partition("hermes -p ")
        target = rest.split(None, 1)[0].strip() if hit and rest.strip() else ""
        if not target:
            continue
        target = "default" if target.casefold() == "default" else target.lower()
        alias = entry.stem if sys.platform == "win32" else entry.name
        if alias == target:
            found.setdefault(target, alias)
        else:
            found[target] = alias
    return found


def alias_refusal(raw: str) -> str | None:
    """Why *raw* cannot name a wrapper file (it is used verbatim under ~/.local/bin), else None."""
    if not homes.PROFILE_ID_RE.fullmatch(raw):
        return f"Invalid alias name {raw!r}. {homes.NAME_RULE}."
    return None


def alias_collision(name: str, home: homes.Home, environ: Mapping[str, str]) -> str | None:
    """Why a wrapper named *name* would shadow something, else None."""
    canon = canonical(name)
    refusal = alias_refusal(canon)
    if refusal is not None:
        return refusal
    if canon in homes.RESERVED_NAMES:
        return f"'{canon}' is a reserved name"
    if canon in SUBCOMMANDS:
        return f"'{canon}' conflicts with a hermes subcommand"
    if _memory_provider(home.path / "plugins" / canon):
        return f"'{canon}' conflicts with the `hermes {canon}` memory provider command"
    existing = shutil.which(canon, path=environ.get("PATH", ""))
    if existing is not None:
        mine = wrapper_path(environ, canon)
        if existing == str(mine) and is_wrapper(mine):
            return None  # our own wrapper: safe to overwrite
        return f"'{canon}' conflicts with an existing command ({existing})"
    return None


def _memory_provider(plugin: Path) -> bool:
    """A user plugin that registers a memory provider (and with it a `hermes <name>` command)."""
    try:
        source = (plugin / "__init__.py").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return False
    return "register_memory_provider" in source or "MemoryProvider" in source


def write_wrapper(alias: str, profile: str, environ: Mapping[str, str]) -> Path | None:
    """`~/.local/bin/<alias>` running `hermes -p <profile>`; a warning on stdout and None when it
    cannot be written."""
    folder = wrapper_dir(environ)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"⚠ Could not create {folder}: {error}")
        return None
    path = wrapper_path(environ, alias)
    try:
        if sys.platform == "win32":
            path.write_text(f"@echo off\r\nhermes -p {profile} %*\r\n", encoding="utf-8")
        else:
            program = shutil.which("hermes", path=environ.get("PATH", "")) or "hermes"
            path.write_text(f'#!/bin/sh\nexec {shlex.quote(program)} -p {profile} "$@"\n', encoding="utf-8")
            path.chmod(path.stat().st_mode | 0o111)
    except OSError as error:
        print(f"⚠ Could not create wrapper at {path}: {error}")
        return None
    return path


def wrapper_dir_on_path(environ: Mapping[str, str]) -> bool:
    return str(wrapper_dir(environ)) in environ.get("PATH", "").split(os.pathsep)


# --- profile.yaml -----------------------------------------------------------------------------------

_WIDTH = 80  # the old writer folds a plain scalar past this column, as its YAML emitter does


def read_meta(home: Path) -> dict[str, Any]:
    """profile.yaml as a mapping ({} when absent, unreadable or not a mapping)."""
    from hermes.core.config import yaml

    try:
        return yaml.parse((home / "profile.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return {}


def write_meta(home: Path, meta: Mapping[str, Any]) -> None:
    """Replace profile.yaml with *meta*, keys in order, laid out as the old writer laid it out."""
    from hermes.core import fs

    fs.atomic_write(home / "profile.yaml", render_meta(meta))


def render_meta(meta: Mapping[str, Any]) -> str:
    from hermes.cli.context import NotBuilt
    from hermes.core.config import yaml

    out = []
    for key, value in meta.items():
        line = yaml.render({key: value})
        if isinstance(value, str) and line == f"{key}: {value}\n":
            line = _folded(key, value)
        elif max(len(part) for part in line.splitlines()) > _WIDTH:
            raise NotBuilt("hermes profile (a long quoted value in profile.yaml)")
        out.append(line)
    return "".join(out)


def _folded(key: str, text: str, indent: int = 2) -> str:
    """`key: text` with a line break where the old emitter put one: before a word that would end past
    the width (unless the line holds only indentation), and at a single space once the width is reached."""
    out, column = [f"{key}: "], len(key) + 2
    for index, chunk in enumerate(re.split(r"( +)", text)):
        if not chunk:
            continue
        if index % 2:  # a run of spaces
            if len(chunk) == 1 and column >= _WIDTH:
                out.append("\n" + " " * indent)
                column = indent
            else:
                out.append(chunk)
                column += len(chunk)
            continue
        if len(chunk) + column > _WIDTH and column > indent:
            out.append("\n" + " " * indent)
            column = indent
        out.append(chunk)
        column += len(chunk)
    return "".join(out) + "\n"


# --- the home skeleton ------------------------------------------------------------------------------

SKELETON = ("cron", "sessions", "logs", "logs/curator", "memories", "pairing", "hooks", "image_cache", "audio_cache",
            "skills")


def initialize_home(home: Path) -> None:
    """The layout every Hermes home has once something ran in it, as the old first run left it: the
    owner-only skeleton folders, the home itself owner-only, and the default SOUL.md when there is none."""
    for part in SKELETON:
        (home / part).mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(home / part, 0o700)
    os.chmod(home, 0o700)
    soul = home / "SOUL.md"
    if not os.path.lexists(soul):
        from hermes.agent.prompt._texts import DEFAULT_IDENTITY

        fd = os.open(soul, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(DEFAULT_IDENTITY)
