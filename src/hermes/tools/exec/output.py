"""What the model sees of a finished command: ANSI stripped, secrets masked per what the command
printed, then a 40/60 head-tail window that holds the notice inside `tool_output.max_bytes`, the
full redacted text spilled to `cache/terminal-output/` when it did not fit; and the meaning of an
exit code that is information, not failure."""

import os
import re
import shlex
import signal
import time
import uuid
from dataclasses import dataclass

from hermes.core import fs
from hermes.core.redact import Mode, Redacted, Redactor, RedactPolicy, Source
from hermes.core.text import strip_ansi
from hermes.tools.files.paths import is_secret_file
from hermes.tools.registry.types import ToolContext

_ENV_DUMPS = frozenset({"env", "printenv", "set", "export", "declare"})
_FILE_READERS = frozenset({"cat", "head", "tail", "type", "bat", "less", "more", "nl", "zcat", "tac", "view", "batcat",
                           "grep", "awk", "sed", "get-content", "gc"})
_PATTERN_FIRST = frozenset({"grep", "awk", "sed"})
_SIGNALS = {
    3: "SIGQUIT (quit from keyboard)", 4: "SIGILL (illegal instruction — corrupt binary or wrong architecture)",
    6: "SIGABRT (abort — assertion failure, fatal runtime error, or glibc abort)",
    7: "SIGBUS (bus error — misaligned or unmapped memory access)",
    8: "SIGFPE (fatal arithmetic error, e.g. integer division by zero)",
    9: "SIGKILL — often the kernel OOM killer on memory exhaustion, or an explicit kill -9",
    11: "SIGSEGV (segmentation fault — the program crashed)",
    13: "SIGPIPE (wrote to a closed pipe — e.g. output piped to a reader that exited)",
    15: "SIGTERM (terminated — kill/timeout or shutdown requested it to stop)",
    24: "SIGXCPU (CPU time limit exceeded)", 25: "SIGXFSZ (file size limit exceeded)"}
_EXIT_MEANINGS: dict[str, dict[int, str]] = {
    **{k: {1: "No matches found (not an error)"} for k in ("grep", "egrep", "fgrep", "rg", "ag", "ack")},
    **{k: {1: "Files differ (expected, not an error)"} for k in ("diff", "colordiff")},
    **{k: {1: "Condition evaluated to false (expected, not an error)"} for k in ("test", "[")},
    "find": {1: "Some directories were inaccessible (partial results may still be valid)"},
    "curl": {6: "Could not resolve host", 7: "Failed to connect to host",
             22: "HTTP response code indicated error (e.g. 404, 500)", 28: "Operation timed out"},
    "git": {1: "Non-zero exit (often normal — e.g. 'git diff' returns 1 when files differ)"}}


@dataclass(frozen=True, slots=True)
class Shown:
    text: str
    total_chars: int
    spill_path: str | None


def exit_meaning(command: str, code: int) -> str | None:
    """grep 1, diff 1 and the like, or a signal death (SIGINT belongs to the interrupt path)."""
    if code < 0 and -code != 2:
        if note := _SIGNALS.get(-code):
            return f"Command terminated by signal {-code}: {note}"
        try:
            name = signal.Signals(-code).name
        except ValueError:
            name = f"signal {-code}"
        return f"Command terminated by {name} (signal {-code})"
    if code > 128 and (note := _SIGNALS.get(code - 128)):
        return f"Exit code {code} usually means the command was terminated by signal {code - 128}: {note}"
    if code <= 0:
        return None
    last = (re.split(r"\s*(?:\|\||&&|[|;])\s*", command) or [command])[-1].strip()
    base = next((w.split("/")[-1] for w in last.split() if "=" not in w or w.startswith("-")), "")
    return _EXIT_MEANINGS.get(base, {}).get(code)


def _segments(command: str) -> list[str]:
    """Pipeline and sequence segments split on unquoted `| ; &` (backslash is no escape: Windows paths)."""
    segments, buf, quote = [], [], None
    for ch in command:
        if quote:
            buf.append(ch)
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch in "|;&":
            if seg := "".join(buf).strip():
                segments.append(seg)
            buf = []
        else:
            buf.append(ch)
    return [*segments, seg] if (seg := "".join(buf).strip()) else segments


def redaction_source(command: str) -> Source:
    """Field rules run only on output that is a credential dump: an env listing or a secret file."""
    for seg in _segments(command):
        tokens = seg.split()
        reader = tokens[0].rsplit("/", 1)[-1].lower() if tokens else ""
        if reader in _FILE_READERS:
            operands = [a for a in tokens[1:] if not a.startswith("-")]
            if any(is_secret_file(a.strip("\"'")) for a in operands[1 if reader in _PATTERN_FIRST else 0:]):
                return Source.SECRET_FILE
    for seg in _segments(command):
        try:
            tokens = shlex.split(seg)
        except ValueError:
            tokens = seg.split()
        if tokens and tokens[0] in _ENV_DUMPS:
            return Source.TEXT
    return Source.TERMINAL


def _window(text: Redacted, limit: int, suffix: str) -> str:
    """Head and tail of *text* around a notice whose length counts toward *limit*, then *suffix*."""
    available = limit - len(suffix)
    if len(suffix) >= limit:
        return suffix[-limit:]
    if len(text) <= available:
        return text + suffix
    notice = ""
    for _ in range(4):  # the notice's length depends on the omitted count and back: a fixed point
        omitted = max(0, len(text) - max(0, available - len(notice)))
        updated = f"\n\n... [OUTPUT TRUNCATED - {omitted:,} chars omitted out of {len(text):,} total] ...\n\n"
        if updated == notice:
            break
        notice = updated
    budget = max(0, available - len(notice))
    head = int(budget * 0.4)
    tail = budget - head
    return text[:head] + notice[:available] + (text[-tail:] if tail else "") + suffix


def _spill(text: str, ctx: ToolContext) -> str | None:
    """The whole redacted output, owner-only, so the model can page it instead of re-running."""
    try:
        directory = ctx.home.mkdir("cache", "terminal-output")
        path = directory / f"out-{int(time.time())}-{os.getpid()}-{uuid.uuid4().hex[:4]}.log"
        fs.write_secret(path, text, encoding="utf-8")
    except OSError:
        return None
    return str(path)


def shown(raw: str, command: str, suffix: str, ctx: ToolContext, *, limit: int, enabled: bool,
          secrets: tuple[str, ...] = ()) -> Shown:
    # A secret source's values first: their placeholder wins over a shape pass that would mask only a part.
    redactor = Redactor(RedactPolicy(enabled=enabled), (*ctx.exact_secrets, *ctx.state.skill_env.values(), *secrets))
    text, source = strip_ansi(raw), redaction_source(command)
    masked = redactor.redact(text, Mode(source=source))
    spill = None
    if len(raw) > limit:
        spill = _spill(str(redactor.redact(text, Mode(source=source, force=True))), ctx)
    return Shown(_window(masked, limit, suffix).strip(), len(raw), spill)
