"""What the model sees of a script's output: ANSI stripped and secrets redacted over the whole text
first (TS11: a cut must never split a secret into a fragment no rule recognises), then cut to
50 KB (40% head, 60% tail) with the full text saved under `cache/exec/` for read_file to page."""

import hashlib
import os
import re
from collections.abc import Callable
from pathlib import Path

from hermes.core.config.views import SecuritySection
from hermes.core.json import JsonObject
from hermes.core.redact import Mode, Redactor, RedactPolicy, Source
from hermes.core.text import strip_ansi
from hermes.tools.registry.types import ToolContext

MAX_STDOUT_BYTES = 50_000
MAX_SPILL_CHARS = 5_000_000
_HEAD_RATIO = 0.4

Redact = Callable[[str], str]


def redactor(ctx: ToolContext) -> Redact:

    enabled = ctx.config.view(SecuritySection).redact_secrets
    engine = Redactor(RedactPolicy(enabled=enabled), ctx.state.skill_env.values())
    return lambda text: str(engine.redact(strip_ansi(text), Mode(source=Source.CODE_OUTPUT)))


def stale_warning(value: object, clean: Redact) -> str:
    if not isinstance(value, list):
        return ""
    names = [name for name in value if isinstance(name, str) and len(name) <= 200
             and all(part.isidentifier() for part in name.split("."))]
    if not names:
        return ""
    shown = clean(", ".join(names[:8])) + (f" and {len(names) - 8} more" if len(names) > 8 else "")
    return (f"Edited on disk after this kernel imported it: {shown}. If this cell used it without "
            "reloading, it ran the OLD code. Run importlib.reload(<module>) (and re-import any names "
            "taken from it), or call again with reset=true to start from fresh imports.")


def _spill(text: str, home: Path) -> str | None:
    """The full (already redacted) output under `cache/exec/`, owner-only; None when it cannot be saved."""
    if len(text) > MAX_SPILL_CHARS:
        text = text[:MAX_SPILL_CHARS] + f"\n\n[... spill capped at {MAX_SPILL_CHARS:,} bytes ...]"
    digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]
    try:
        directory = home / "cache" / "exec"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / f"stdout-{digest}.txt"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:
            fh.write(text)
        return str(path)
    except OSError:
        return None


def capped(text: str, home: Path) -> tuple[str, JsonObject]:
    """The text the result carries and the byte accounting beside it (a client may re-cut the text)."""
    data = text.encode("utf-8", "replace")
    total, kept = len(data), min(len(data), MAX_STDOUT_BYTES)
    meta: JsonObject = {"stdout_truncated": total > kept, "stdout_bytes_captured": kept,
                            "stdout_bytes_total": total, "stdout_bytes_omitted": total - kept}
    if total <= MAX_STDOUT_BYTES:
        return data.decode("utf-8", "replace"), meta
    head = int(MAX_STDOUT_BYTES * _HEAD_RATIO)
    shown = (data[:head].decode("utf-8", "replace")
             + f"\n\n... [OUTPUT TRUNCATED - {total - kept:,} bytes omitted out of {total:,} total] ...\n\n"
             + data[-(MAX_STDOUT_BYTES - head):].decode("utf-8", "replace"))
    if path := _spill(text, home):
        meta["warning"] = ("execute_code stdout was truncated (head/tail shown); the script did run. FULL output saved "
                           f'to {path} — page it with read_file(path="{path}", offset=...) instead of re-running.')
        meta["stdout_spill_path"] = path
    else:
        meta["warning"] = ("execute_code stdout was truncated; the script did run, but only the captured head/tail "
                           "output is included. Re-run only with narrower output if the omitted data is required.")
    return shown, meta


def interrupted(text: str, reason: str) -> str:
    marker = f"[execution interrupted — {reason}]" if reason else "[execution interrupted]"
    return f"{text}\n{marker}" if text else marker


def with_timeout(text: str, message: str) -> str:
    """The timeout goes in the output too: an empty output reads as "nothing happened"."""
    return f"{text}\n\n⏰ {message}" if text else f"⏰ {message}"


def hint(trace: str, tools: frozenset[str]) -> str | None:
    """One recovery hint for the failures scripts hit most."""
    window = trace[:4000]
    if m := re.search(r"cannot import name '(\w+)' from 'hermes_tools'", window):
        name = m.group(1)
        if name in ("json_parse", "shell_quote", "retry"):
            return (f"Import helpers with `from hermes_tools import {name}`. If that import failed, the generated "
                    "module may be stale or another hermes_tools may be first on sys.path. Check hermes_tools.__file__ "
                    "and retry with reset=true.")
        return (f"'{name}' is not available inside the execute_code sandbox. Importable tools here: "
                f"{', '.join(sorted(tools)) or 'none'}. For anything else, use the normal tool call instead of "
                "execute_code.")
    if m := re.search(r"NameError: name '(json_parse|shell_quote|retry)' is not defined", window):
        return f"Import {m.group(1)} before calling it: from hermes_tools import {m.group(1)}"
    if m := re.search(r"ModuleNotFoundError: No module named '([\w.]+)'", window):
        return (f"'{m.group(1)}' is not installed in the sandbox interpreter. Use Python stdlib inside execute_code, "
                "or run the code via terminal() with the project venv's python instead.")
    if re.search(r"TypeError: string indices must be integers|AttributeError: 'str' object has no attribute 'get'",
                 window):
        return ("Tool functions in the sandbox return DICTS (already parsed) — do not json.loads() them or index them "
                "like strings. Example: read_file(path)['content'].")
    return None
