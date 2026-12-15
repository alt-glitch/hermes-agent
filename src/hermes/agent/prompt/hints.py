"""Progressive subdirectory hints: as tool calls reach into a directory below the working directory, its project
context file (AGENTS.md, CLAUDE.md, .cursorrules) joins that tool's result the first time, so the instructions
of the area being worked on arrive when they matter, without touching the system prompt (the cached prefix
holds). The start-up prompt covers the working directory itself (`context_files`).

`main`'s `agent/subdirectory_hints.py` (12724e6295, #5291) and its fixes: only directories inside the working
directory (f4953bc648); never under a home the app fell back to, or a container's (018d982bd9, #76902); a hint
file whose link leaves the tree or lands on a denied file is never read (5aca5406f0), contained by its own
directory when the root is `$HOME` or above (2ee27671cd); the same text reached twice is sent once (5bbd0dbd86);
dependency and build trees are skipped (5bbd0dbd86); `AGENTS.override.md` first (a8d5e16ccf); a slow read is
skipped (972b94bd29); over 32k the head and tail are kept around a marker naming the file (d61cff60e3); the
operand of a `cd` that starts a shell segment is a path (7d61b4872a, 088d292d36); a session that skips context
files gets no hints either (5148b76677, #9441). One difference: what was sent is forgotten when the
conversation's context is (a compaction or a rewind starts a new `ConversationState.epoch`), so a hint that left
the context is sent again on the next touch.
"""

import hashlib
import logging
import shlex
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.agent.notices import neutralise
from hermes.agent.prompt import context_files
from hermes.core import units
from hermes.tools.files.search import PRUNE_DIRS
from hermes.tools.knowledge import threats

logger = logging.getLogger(__name__)

NAMES = ("AGENTS.override.md", "AGENTS.md", "agents.md", "CLAUDE.md", "claude.md", ".cursorrules")
MAX_CHARS = 32_000                     # a guard against a stray huge file in a vendored tree, not a target
_PATH_KEYS = ("path", "file_path", "workdir")
_COMMAND_TOOLS = frozenset({"terminal"})
_ANCESTORS = 5                         # levels walked up from each path
_NAVIGATION = frozenset({"cd", "pushd"})
_OPERATORS = frozenset({"&&", "||", "|", ";", "&", ";;", "|&", "(", ")"})
_CONTAINER_HOMES = frozenset({Path("/home"), Path("/root"), Path("/workspace")})
_HOST_HOME_MOUNTS = frozenset({".home", "host-home", "host_home"})


@dataclass(slots=True)
class Hints:
    """One conversation's discovery state for one working directory and one context epoch."""

    root: Path                         # the working directory, resolved
    home: Path | None                  # the user's home (None: unknown, so every root counts as wide)
    seconds: units.Seconds             # a hint file read that takes longer is skipped
    denied: Callable[[Path], bool]     # the file tools' read deny-list
    off: bool = False                  # a home or container root: not a project, nothing is discovered
    loaded: set[Path] = field(default_factory=set)
    digests: set[str] = field(default_factory=set)

    @classmethod
    def at(cls, cwd: Path, home: Path | None, seconds: units.Seconds, denied: Callable[[Path], bool]) -> Hints:
        """Discovery rooted at *cwd*: the root itself is taken as loaded (the prompt carries its file), and its
        file's text is not sent again when another directory holds the same."""
        root = cwd.resolve()
        hints = cls(root, home, seconds, denied, off=_home_like(root, home), loaded={root})
        if (seen := hints._first(root, root, timed=False)) is not None and seen[1]:
            hints.digests.add(_digest(seen[1]))
        return hints

    def after(self, tool: str, arguments: Mapping[str, object]) -> str | None:
        """The hint text to append to *tool*'s result ("\\n\\n" then one block per newly reached directory), or
        None."""
        if self.off:
            return None
        found = [hint for directory in sorted(self._directories(tool, arguments)) if (hint := self._load(directory))]
        return "\n\n" + "\n\n".join(found) if found else None

    def _directories(self, tool: str, arguments: Mapping[str, object]) -> set[Path]:
        candidates: set[Path] = set()
        for key in _PATH_KEYS:
            value = arguments.get(key)
            if isinstance(value, str) and value.strip():
                self._candidate(value, candidates)
        command = arguments.get("command") if tool in _COMMAND_TOOLS else None
        if isinstance(command, str):
            for target in _navigated(command):
                self._candidate(target, candidates)
            try:
                tokens = shlex.split(command)
            except ValueError:
                tokens = command.split()
            for token in tokens:
                if token.startswith(("-", "http://", "https://", "git@")) or ("/" not in token and "." not in token):
                    continue
                self._candidate(token, candidates)
        return candidates

    def _candidate(self, raw: str, candidates: set[Path]) -> None:
        """*raw*'s directory and its ancestors up to the first one already loaded, so reading
        `project/src/main.py` still finds `project/AGENTS.md`."""
        try:
            path = Path(self._expanded(raw))
            path = (path if path.is_absolute() else self.root / path).resolve()
            if path.suffix or (path.exists() and path.is_file()):
                path = path.parent
            for _ in range(_ANCESTORS):
                if path in self.loaded:
                    break
                if self._valid(path):
                    candidates.add(path)
                if path.parent == path:
                    break
                path = path.parent
        except (OSError, ValueError, RuntimeError):
            pass

    def _expanded(self, raw: str) -> str:
        if self.home is not None and (raw == "~" or raw.startswith("~/")):
            return str(self.home) + raw[1:]
        return raw

    def _valid(self, path: Path) -> bool:
        try:
            if not path.is_dir():
                return False
        except OSError:
            return False
        if path in self.loaded or not path.is_relative_to(self.root):
            return False
        return not any(part in PRUNE_DIRS for part in path.relative_to(self.root).parts)

    def _load(self, directory: Path) -> str | None:
        self.loaded.add(directory)
        if not directory.is_relative_to(self.root):
            return None
        seen = self._first(directory, self._containment(directory), timed=True)
        if seen is None:
            return None
        path, content = seen
        digest = _digest(content)
        if digest in self.digests:
            return None
        self.digests.add(digest)
        shown = self._shown(path)
        if findings := threats.scan(content, "context"):
            logger.warning("Context file %s blocked: %s", path.name, ", ".join(findings))
            content = (f"[BLOCKED: {path.name} contained potential prompt injection ({', '.join(findings)}). "
                       "Content not loaded.]")
        content = context_files.truncate(content, path.name, MAX_CHARS, read_path=shown)
        return f"[Subdirectory context discovered: {shown}]\n{neutralise(content)}"

    def _first(self, directory: Path, root: Path, *, timed: bool) -> tuple[Path, str] | None:
        """The first non-empty hint file in *directory* whose target stays inside *root* and is not denied."""
        for name in NAMES:
            candidate = directory / name
            try:
                if not candidate.is_file():
                    continue
                target = candidate.resolve()
            except (OSError, RuntimeError):
                continue
            if not target.is_relative_to(root) or self.denied(target):
                continue
            try:
                text = context_files.read_within(target, self.seconds) if timed else \
                    target.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError):
                continue
            if text and (text := text.strip()):
                return candidate, text
        return None

    def _containment(self, directory: Path) -> Path:
        """The root a hint file found in *directory* must resolve inside: the working directory, unless that is
        `$HOME` or above (a dotfiles repo, a session rooted at home), when it is the file's own directory."""
        try:
            wide = self.home is None or self.home.resolve().is_relative_to(self.root)
        except (OSError, RuntimeError):
            wide = True
        return directory if wide else self.root

    def _shown(self, path: Path) -> str:
        """Relative to the working directory, else `~/`-relative, else absolute."""
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            pass
        if self.home is not None:
            try:
                return "~/" + path.relative_to(self.home).as_posix()
            except ValueError:
                pass
        return str(path)


def _digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _home_like(root: Path, home: Path | None) -> bool:
    """A home the app or a container fell back to is not a project: every file under it would be "inside"."""
    if (home is not None and root == home) or root in _CONTAINER_HOMES or root.parent in _CONTAINER_HOMES:
        return True
    return any(part in _HOST_HOME_MOUNTS for part in root.parts)


def _navigated(command: str) -> list[str]:
    """Operands of a `cd`/`pushd` that starts a shell segment (`echo cd backend` is prose; bare `cd` and `cd -`
    name nothing)."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return []
    targets, start = [], True
    for index, token in enumerate(tokens):
        if token in _OPERATORS:
            start = True
            continue
        if start and token in _NAVIGATION:
            operand = next((t for t in tokens[index + 1:] if t in _OPERATORS or not t.startswith("-")), None)
            if operand and operand not in _OPERATORS:
                targets.append(operand)
        start = False
    return targets
