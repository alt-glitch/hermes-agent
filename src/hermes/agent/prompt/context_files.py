"""Project context files, and the read and truncation rules SOUL.md shares with them.

One project-context kind loads, the first with a non-empty file: `.hermes.md`/`HERMES.md`
(nearest, walking up to the git root) -> the `AGENTS.override.md|AGENTS.md|agents.md` chain
from the git root down to the cwd -> `CLAUDE.md|claude.md` (cwd) -> `.cursorrules` plus
`.cursor/rules/*.mdc` (cwd).
"""

import enum
import logging
import os
import queue
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from hermes.agent.compaction.policy import rough
from hermes.agent.prompt.facts import Facts
from hermes.tools.knowledge import threats

logger = logging.getLogger(__name__)

_MAX_CHARS = 20_000
_HEAD, _TAIL = 0.7, 0.2
_WINDOW_FRACTION, _CEILING, _CHARS_PER_TOKEN = 0.06, 500_000, 4
# Secret-bearing env files are never loaded, even when a context file links to one in-tree.
_ENV_FILES = frozenset({".env", ".env.local", ".env.development", ".env.production", ".env.test", ".env.staging",
                        ".envrc"})
_HEADING = re.compile(r"#{1,6} \S")


def read_text(path: Path, facts: Facts) -> str | None:
    """`path.read_text()` on a daemon thread: a network filesystem can block a cold read forever,
    which would stall the first turn. None after `context_file_read_timeout` seconds."""
    timeout = facts.inputs.config.get("context_file_read_timeout")
    timeout = float(timeout) if isinstance(timeout, (int, float)) and timeout > 0 else 5.0
    result: queue.Queue[str | Exception] = queue.Queue(maxsize=1)

    def reader() -> None:
        try:
            result.put(path.read_text(encoding="utf-8-sig"))
        except Exception as error:  # re-raised on the caller's thread
            result.put(error)

    threading.Thread(target=reader, daemon=True, name=f"context-read:{path.name}").start()
    try:
        value = result.get(timeout=timeout)
    except queue.Empty:
        logger.warning("Context file %s read timed out after %.1fs; skipping", path, timeout)
        return None
    if isinstance(value, Exception):
        raise value
    return value


def _cap(facts: Facts) -> int:
    configured = facts.inputs.config.get("context_file_max_chars")
    if isinstance(configured, (int, float)) and not isinstance(configured, bool) and configured > 0:
        return int(configured)
    if facts.context_length is None:
        return _MAX_CHARS
    return max(_MAX_CHARS, min(int(facts.context_length * _CHARS_PER_TOKEN * _WINDOW_FRACTION), _CEILING))


def truncate(content: str, filename: str, facts: Facts, *, read_path: str) -> str:
    """Head and tail kept around a marker naming the omitted headings and the file to read."""
    limit = _cap(facts)
    if len(content) <= limit:
        return content
    logger.warning("Context file %s TRUNCATED: %d chars exceeds limit of %d", filename, len(content), limit)
    head, tail = int(limit * _HEAD), int(limit * _TAIL)
    lost = [title for at, title in _headings(content) if head <= at < len(content) - tail]
    lost = [*lost[:15], "..."] if len(lost) > 15 else lost
    sections = f" Omitted sections: {'; '.join(lost)}." if lost else ""
    marker = (f"\n\n[...truncated {filename}: kept {head}+{tail} of {len(content)} chars. The middle is "
              f"omitted.{sections} If you need the full instructions, read the complete file with the read_file "
              f"tool: {read_path}]\n\n")
    return content[:head] + marker + content[-tail:]


def _headings(content: str) -> Iterator[tuple[int, str]]:
    """`(offset of its line, title)` of each Markdown heading; `#` lines in code fences are code."""
    fenced, offset = False, 0
    for line in content.splitlines(keepends=True):
        text = line.strip()
        if text.startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and _HEADING.match(text):
            yield offset, text.lstrip("#").strip()
        offset += len(line)


def scanned(content: str, label: str) -> str:
    """Project files arrive with a checkout, so a scan hit blocks the file."""
    content = content.removeprefix("﻿")
    findings = threats.scan(content, "context")
    if not findings:
        return content
    logger.warning("Context file %s blocked: %s", label, ", ".join(findings))
    return f"[BLOCKED: {label} contained potential prompt injection ({', '.join(findings)}). Content not loaded.]"


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:  # a parent the process may not stat is "not there", not a crash
        return False


def _git_root(start: Path) -> Path | None:
    return next((p for p in (start, *start.parents) if _exists(p / ".git")), None)


def _containment(anchor: Path, directory: Path, facts: Facts) -> Path:
    """A file found in *directory* must resolve inside *anchor* (git root or cwd), unless the
    anchor is `$HOME` or above: then it must stay inside its own directory."""
    try:
        wide = Path(facts.user_home).resolve().is_relative_to(anchor) if facts.user_home else True
    except (OSError, RuntimeError):
        wide = True
    return directory if wide else anchor


def _read(path: Path, root: Path, facts: Facts) -> str | None:
    """Stripped text, "" when empty or unreadable, None when the link target leaves *root* or is
    a secret env file (a checked-in `AGENTS.md -> ~/.aws/credentials` must not load)."""
    if not _exists(path):
        return ""
    try:
        target = path.resolve()
    except (OSError, RuntimeError):
        return None
    if not target.is_relative_to(root) or target.name.casefold() in _ENV_FILES:
        logger.warning("Skipping context file %s: it resolves outside %s or to a protected file", path, root)
        return None
    try:
        return (read_text(target, facts) or "").strip()
    except (OSError, UnicodeDecodeError) as error:
        logger.debug("Could not read %s: %s", target, error)
        return ""


def _section(content: str, label: str, warn_name: str, path: Path, facts: Facts) -> str:
    return truncate(f"## {label}\n\n{scanned(content, label)}", warn_name, facts, read_path=str(path))


def _hermes_md(cwd: Path, facts: Facts) -> str:
    """Nearest `.hermes.md`/`HERMES.md` up to the git root; outside a repo the cwd only, so a
    file planted in /tmp or /home is never picked up."""
    stop = _git_root(cwd)
    for directory in [cwd, *cwd.parents] if stop else [cwd]:
        found = next((directory / n for n in (".hermes.md", "HERMES.md") if _is_file(directory / n)), None)
        if found is not None:
            label = str(found.relative_to(cwd)) if found.is_relative_to(cwd) else found.name
            content = _read(found, _containment(stop or cwd, found.parent, facts), facts)
            return _section(_strip_frontmatter(content), label, ".hermes.md", found, facts) if content else ""
        if directory == stop:
            return ""
    return ""


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _strip_frontmatter(content: str) -> str:
    content = content.lstrip("﻿")
    end = content.find("\n---", 3) if content.startswith("---") else -1
    return (content[end + 4:].lstrip("\n") or content) if end != -1 else content


def _agents_chain(cwd: Path) -> list[Path]:
    """Git root first, cwd last (deeper wins by coming later); the cwd alone outside a repo."""
    root = _git_root(cwd)
    if root is None or root == cwd:
        return [cwd]
    parts = cwd.relative_to(root).parts
    return [root] + [root.joinpath(*parts[: i + 1]) for i in range(len(parts))]


def _agents_md(cwd: Path, facts: Facts) -> str:
    """One section per directory on the chain (first non-empty name wins per directory);
    identical copies further down are dropped; the merged chain gets one more cap."""
    anchor = _git_root(cwd) or cwd
    sections: list[str] = []
    seen: set[str] = set()
    for directory in _agents_chain(cwd):
        root = _containment(anchor, directory, facts)
        for name in ("AGENTS.override.md", "AGENTS.md", "agents.md"):
            candidate = directory / name
            if not _exists(candidate):
                continue
            content = _read(candidate, root, facts)
            label = name if directory == cwd else os.path.relpath(candidate, cwd)
            if content and content not in seen:
                seen.add(content)
                sections.append(_section(content, label, label, candidate, facts))
            if content:
                break
    if len(sections) <= 1:
        return sections[0] if sections else ""
    return truncate("\n\n".join(sections), "AGENTS.md (directory chain)", facts, read_path=str(cwd / "AGENTS.md"))


def _claude_md(cwd: Path, facts: Facts) -> str:
    root = _containment(_git_root(cwd) or cwd, cwd, facts)
    for name in ("CLAUDE.md", "claude.md"):
        candidate = cwd / name
        if _exists(candidate) and (content := _read(candidate, root, facts)):
            return _section(content, name, "CLAUDE.md", candidate, facts)
    return ""


def _cursorrules(cwd: Path, facts: Facts) -> str:
    candidates = [(".cursorrules", cwd / ".cursorrules")]
    rules = cwd / ".cursor" / "rules"
    try:
        if rules.is_dir():
            candidates += [(f".cursor/rules/{f.name}", f) for f in sorted(rules.glob("*.mdc"))]
    except OSError:
        pass
    root = _containment(_git_root(cwd) or cwd, cwd, facts)
    body = "".join(f"## {label}\n\n{scanned(content, label)}\n\n" for label, path in candidates
                   if _exists(path) and (content := _read(path, root, facts)))
    return truncate(body, ".cursorrules", facts, read_path=str(cwd / ".cursorrules")) if body else ""


def render(facts: Facts) -> str:
    """The `# Project Context` block, or "" when no project file loads or the cwd is gone."""
    try:
        cwd = facts.inputs.cwd.resolve()
    except OSError as error:
        logger.warning("skipping project-context discovery: could not resolve the working directory: %s", error)
        return ""
    for loader in (_hermes_md, _agents_md, _claude_md, _cursorrules):
        if section := loader(cwd, facts):
            return ("# Project Context\n\nThe following project context files have been loaded and should be "
                    "followed:\n\n" + section)
    return ""


# --- the manifest `/context` lists (`main`'s `agent/context_file_sources.py`) -----------------------

class Status(enum.StrEnum):
    """What became of one context file the prompt considered."""

    LOADED = "loaded"
    TRUNCATED = "truncated"            # over `context_file_max_chars`: loaded head and tail
    SHADOWED = "shadowed"              # a higher-priority kind loaded instead
    BLOCKED = "blocked"                # the injection scan refused a project file
    FLAGGED = "flagged"                # the user's own SOUL.md matched the scan: loaded, flagged
    EMPTY = "empty"
    UNREADABLE = "unreadable"
    SKIPPED = "skipped"                # resolves outside the project or to a protected file


@dataclass(frozen=True, slots=True)
class ContextFile:
    """One file the prompt considered: its label (as the prompt names it), path, size and rough token
    estimate, and what became of it."""

    label: str
    path: Path
    chars: int
    tokens: int
    status: Status

    @property
    def loaded(self) -> bool:
        return self.status in (Status.LOADED, Status.TRUNCATED, Status.FLAGGED)


def _candidates(cwd: Path, facts: Facts) -> list[tuple[str, str, Path, str | None]]:
    """Every project-context file on disk as (kind, label, path, content), in the prompt's priority
    order; "" empty or unreadable, None refused by containment (the same reads `render` makes)."""
    found: list[tuple[str, str, Path, str | None]] = []
    stop = _git_root(cwd)
    for directory in [cwd, *cwd.parents] if stop else [cwd]:
        hit = next((directory / n for n in (".hermes.md", "HERMES.md") if _is_file(directory / n)), None)
        if hit is not None:
            label = str(hit.relative_to(cwd)) if hit.is_relative_to(cwd) else hit.name
            found.append(("hermes", label, hit, _read(hit, _containment(stop or cwd, hit.parent, facts), facts)))
            break
        if directory == stop:
            break
    anchor = stop or cwd
    for directory in _agents_chain(cwd):
        root = _containment(anchor, directory, facts)
        for name in ("AGENTS.override.md", "AGENTS.md", "agents.md"):
            candidate = directory / name
            if not _exists(candidate):
                continue
            content = _read(candidate, root, facts)
            found.append(("agents", name if directory == cwd else os.path.relpath(candidate, cwd), candidate, content))
            if content:
                break
    root = _containment(anchor, cwd, facts)
    for name in ("CLAUDE.md", "claude.md"):
        candidate = cwd / name
        if _exists(candidate):
            content = _read(candidate, root, facts)
            found.append(("claude", name, candidate, content))
            if content:
                break
    rules = [(".cursorrules", cwd / ".cursorrules")]
    try:
        if (cwd / ".cursor" / "rules").is_dir():
            rules += [(f".cursor/rules/{f.name}", f) for f in sorted((cwd / ".cursor" / "rules").glob("*.mdc"))]
    except OSError:
        pass
    found += [("cursor", label, path, _read(path, root, facts)) for label, path in rules if _exists(path)]
    return found


def _empty(path: Path) -> Status:
    try:
        return Status.UNREADABLE if path.stat().st_size > 0 else Status.EMPTY
    except OSError:
        return Status.UNREADABLE


def _verdict(content: str, rendered: str, cap: int, *, user_authored: bool = False) -> Status:
    """*content*'s scan verdict, else whether *rendered* (what the prompt would carry) is over *cap*."""
    if threats.scan(content.removeprefix("\ufeff"), "context"):
        return Status.FLAGGED if user_authored else Status.BLOCKED
    return Status.TRUNCATED if len(rendered) > cap else Status.LOADED


def sources(facts: Facts, soul: Path | None, *, user_authored: bool = True) -> tuple[ContextFile, ...]:
    """The context files the prompt considered, in its priority order, then *soul* (the profile's
    SOUL.md, None to leave it out): what `/context` lists under "Context files"."""
    if facts.skip_context_files:
        return ()
    cap, out = _cap(facts), list[ContextFile]()
    try:
        cwd = facts.inputs.cwd.resolve()
    except OSError:
        cwd = None
    winner: str | None = None
    for kind, label, path, content in _candidates(cwd, facts) if cwd is not None else ():
        if content is None:
            content, status = "", Status.SKIPPED
        elif not content:
            status = _empty(path)
        elif winner in (None, kind):
            winner = kind
            status = _verdict(content, f"## {label}\n\n{content}", cap)
        else:
            status = Status.SHADOWED
        out.append(ContextFile(label, path, len(content), rough(content), status))
    if soul is not None and _exists(soul):
        try:
            content = (read_text(soul, facts) or "").strip()
        except (OSError, UnicodeDecodeError):
            content = ""
        status = _verdict(content, content, cap, user_authored=user_authored) if content else _empty(soul)
        out.append(ContextFile("SOUL.md", soul, len(content), rough(content), status))
    return tuple(out)
