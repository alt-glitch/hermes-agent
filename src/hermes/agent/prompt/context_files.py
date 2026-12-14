"""Project context files, and the read and truncation rules SOUL.md shares with them.

One project-context kind loads, the first with a non-empty file: `.hermes.md`/`HERMES.md`
(nearest, walking up to the git root) -> the `AGENTS.override.md|AGENTS.md|agents.md` chain
from the git root down to the cwd -> `CLAUDE.md|claude.md` (cwd) -> `.cursorrules` plus
`.cursor/rules/*.mdc` (cwd).
"""

import logging
import os
import queue
import re
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.agent.compaction.policy import rough
from hermes.agent.prompt.facts import Facts
from hermes.agent.prompt.types import ContextFile
from hermes.core import units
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
    return read_within(path, read_seconds(facts.inputs.config.data))


def read_seconds(config: Mapping[str, object]) -> units.Seconds:
    """`context_file_read_timeout` (default five seconds)."""
    timeout = config.get("context_file_read_timeout")
    return units.seconds(timeout if isinstance(timeout, (int, float)) and timeout > 0 else 5.0)


def read_within(path: Path, timeout: units.Seconds) -> str | None:
    """`path.read_text()` on a daemon thread; None after *timeout* seconds."""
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


def cap(facts: Facts) -> int:
    """The prompt's limit for one context file: `context_file_max_chars`, else scaled to the window."""
    configured = facts.inputs.config.get("context_file_max_chars")
    if isinstance(configured, (int, float)) and not isinstance(configured, bool) and configured > 0:
        return int(configured)
    if facts.context_length is None:
        return _MAX_CHARS
    return max(_MAX_CHARS, min(int(facts.context_length * _CHARS_PER_TOKEN * _WINDOW_FRACTION), _CEILING))


def truncate(content: str, filename: str, limit: int, *, read_path: str) -> str:
    """*content* within *limit* characters (`cap` for the prompt's files): head and tail kept around a marker naming
    the omitted headings and the file to read; unchanged when it fits."""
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


def empty_file(label: str, path: Path) -> ContextFile:
    try:
        if path.stat().st_size == 0:
            return ContextFile(label, 0, "empty")
    except OSError:
        pass
    return ContextFile(label, 0, "unreadable")


def scanned(source: str, label: str, facts: Facts, files: list[ContextFile] | None, *,
            soul: bool = False, user_authored: bool = False) -> str:
    """Price the source file, but scan and cap only the instructions sent to the model."""
    content = _strip_frontmatter(source) if label in (".hermes.md", "HERMES.md") else source.removeprefix("﻿")
    findings = threats.scan(content, "context")
    if files is not None:
        size = len(content) if soul else len(content) + len(f"## {label}\n\n")
        if findings:
            files.append(ContextFile(label, rough(source), "flagged" if user_authored else "blocked"))
        else:
            files.append(ContextFile(label, rough(source), "truncated" if size > cap(facts) else "loaded"))
    if not findings:
        return content
    if user_authored:
        logger.warning("User-authored SOUL.md matched context patterns: %s", ", ".join(findings))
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


@dataclass(frozen=True, slots=True)
class _Candidate:
    label: str
    path: Path
    content: str | None


def _hermes_md(cwd: Path, facts: Facts) -> Iterator[_Candidate]:
    """Nearest match up to the repository root. Never load a file planted above a standalone workspace."""
    stop = _git_root(cwd)
    for directory in [cwd, *cwd.parents] if stop else [cwd]:
        for name in (".hermes.md", "HERMES.md"):
            path = directory / name
            if _is_file(path):
                yield _Candidate(name, path, _read(path, _containment(stop or cwd, directory, facts), facts))
                return
        if directory == stop:
            return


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


def _alternatives(directory: Path, cwd: Path, root: Path, names: tuple[str, ...], facts: Facts) -> Iterator[_Candidate]:
    for name in names:
        path = directory / name
        if _exists(path):
            content = _read(path, root, facts)
            yield _Candidate(name if directory == cwd else os.path.relpath(path, cwd), path, content)
            if content:
                break


def _agents_md(cwd: Path, facts: Facts) -> Iterator[_Candidate]:
    anchor = _git_root(cwd) or cwd
    for directory in _agents_chain(cwd):
        yield from _alternatives(directory, cwd, _containment(anchor, directory, facts),
                                 ("AGENTS.override.md", "AGENTS.md", "agents.md"), facts)


def _claude_md(cwd: Path, facts: Facts) -> Iterator[_Candidate]:
    root = _containment(_git_root(cwd) or cwd, cwd, facts)
    yield from _alternatives(cwd, cwd, root, ("CLAUDE.md", "claude.md"), facts)


def _cursorrules(cwd: Path, facts: Facts) -> Iterator[_Candidate]:
    rules = cwd / ".cursor" / "rules"
    paths = [cwd / ".cursorrules"]
    try:
        if rules.is_dir():
            paths.extend(sorted(rules.glob("*.mdc")))
    except OSError:
        pass
    root = _containment(_git_root(cwd) or cwd, cwd, facts)
    for path in paths:
        if _exists(path):
            yield _Candidate(path.relative_to(cwd).as_posix(), path, _read(path, root, facts))


def render(facts: Facts, files: list[ContextFile] | None = None) -> str:
    """Normal turns stop at the first winning family. /context also explains shadowed files."""
    try:
        cwd = facts.inputs.cwd.resolve()
    except OSError as error:
        logger.warning("skipping project-context discovery: could not resolve the working directory: %s", error)
        return ""
    project = ""
    families = ((".hermes.md", _hermes_md(cwd, facts)), ("AGENTS.md", _agents_md(cwd, facts)),
                ("CLAUDE.md", _claude_md(cwd, facts)), (".cursorrules", _cursorrules(cwd, facts)))
    for family, candidates in families:
        sections: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            content, label, path = candidate.content, candidate.label, candidate.path
            if not content or project:
                if files is not None:
                    if content is None:
                        files.append(ContextFile(label, 0, "skipped"))
                    elif not content:
                        files.append(empty_file(label, path))
                    else:
                        files.append(ContextFile(label, rough(content), "shadowed"))
                continue
            safe = scanned(content, label, facts, files)
            if family == "AGENTS.md":
                if content in seen:
                    continue
                seen.add(content)
            section = f"## {label}\n\n{safe}"
            if family == ".cursorrules":
                sections.append(section + "\n\n")
            else:
                name = label if family == "AGENTS.md" else family
                sections.append(truncate(section, name, cap(facts), read_path=str(path)))
        if not sections:
            continue
        if family == ".cursorrules":
            project = truncate("".join(sections), ".cursorrules", cap(facts), read_path=str(cwd / ".cursorrules"))
        elif len(sections) > 1:
            project = truncate("\n\n".join(sections), "AGENTS.md (directory chain)", cap(facts),
                               read_path=str(cwd / "AGENTS.md"))
        else:
            project = sections[0]
        if files is None:
            break
    return ("# Project Context\n\nThe following project context files have been loaded and should be "
            "followed:\n\n" + project) if project else ""
