"""User-configured shell providers (`tts.providers.<name>` and `stt.providers.<name>`, `type: command`).

A `{placeholder}` is shell-quoted for the quote context it sits in; `{{` and `}}` stay literal, and so
does a backslash-escaped `\\{name}` (substituting it would splice the template's backslash into the
value's escape and revive `$(...)`). The command runs under `/bin/sh -c` in its own process tree with
the allowlisted child environment plus the names the provider grants, never a Hermes credential
(TS12); its timeout is an idle timeout, reset whenever it prints.
"""

import re
import selectors
import shlex
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hermes.core import units

if TYPE_CHECKING:
    from hermes.model import Cancel

# Credentials the voice code itself reads; model-provider keys are added from the provider table.
_VOICE_CREDENTIALS = frozenset({
    "VOICE_TOOLS_OPENAI_KEY", "OPENAI_API_KEY", "ELEVENLABS_API_KEY", "MISTRAL_API_KEY", "XAI_API_KEY",
    "DEEPINFRA_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "MINIMAX_API_KEY", "MINIMAX_CN_API_KEY",
    "GROQ_API_KEY", "TOOL_GATEWAY_USER_TOKEN", "FAL_KEY"})
_VENDORS = frozenset({"HERMES", "TOOL", "GATEWAY", "NOUS", "VOICE", "ANTHROPIC", "OPENAI", "CLAUDE"})


class CommandFailed(Exception):
    """The command exited non-zero (`code`) or went quiet past its timeout (`code` None)."""

    def __init__(self, code: int | None, stdout: str, stderr: str) -> None:
        super().__init__(code)
        self.code, self.stdout, self.stderr = code, stdout, stderr

    def detail(self) -> str:
        parts = [f"{name}: {text.strip()}" for name, text in (("stderr", self.stderr), ("stdout", self.stdout))
                 if text.strip()]
        return "; ".join(parts) or "no command output"


def _quote_context(template: str, position: int) -> str | None:
    """The shell quote (`'` or `"`) open just before *position*, or None."""
    quote: str | None = None
    escaped = False
    i = 0
    while i < position:
        char = template[i]
        if quote == "'":
            quote = None if char == "'" else quote
        elif quote == '"':
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "\\":
            i += 1
        i += 1
    return quote


def _quote(value: str, context: str | None) -> str:
    if context == "'":
        return value.replace("'", "'\\''")
    if context == '"':
        return value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return shlex.quote(value)


def render(template: str, values: Mapping[str, str]) -> str:
    """*template* with each `{name}` (or `{{name}}`) replaced by its value quoted for its position."""
    names = "|".join(re.escape(name) for name in values)
    pattern = re.compile(rf"(?<!\\)(?<!\$)(?:\{{\{{(?P<double>{names})\}}\}}|\{{(?P<single>{names})\}})")
    swapped: list[str] = []

    def mark(match: re.Match[str]) -> str:
        name = match.group("double") or match.group("single")
        swapped.append(_quote(values[name], _quote_context(template, match.start())))
        return f"\x00{len(swapped) - 1}\x00"

    marked = pattern.sub(mark, template).replace("{{", "{").replace("}}", "}")
    return re.sub(r"\x00(\d+)\x00", lambda m: swapped[int(m[1])], marked)


def timeout(entry: Mapping[str, Any], default: float) -> float:
    raw = entry.get("timeout", entry.get("timeout_seconds", default))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(default)
    return value if value > 0 else float(default)


def output_format(entry: Mapping[str, Any], allowed: Iterable[str], default: str) -> str:
    fmt = str(entry.get("format") or entry.get("output_format") or default).strip().lower().lstrip(".")
    return fmt if fmt in set(allowed) else default


_SECRET_SHAPED = re.compile(r"(TOKEN|SECRET|PASSW|PASSPHRASE|CREDENTIAL|API_?KEY|PRIVATE|_KEY$|_AUTH$|COOKIE)")


def _refused_grant(name: str, known: frozenset[str], vendors: frozenset[str]) -> bool:
    """A credential Hermes reads: a name it consumes (or its numbered pool sibling `NAME_2`), or any
    credential-shaped name in a vendor's or Hermes's own namespace (`ANTHROPIC_AUTH_TOKEN`). A user's own
    `MY_ASR_TOKEN` stays grantable."""
    upper = re.sub(r"_\d+$", "", name.upper())
    return upper in known or (bool(_SECRET_SHAPED.search(upper)) and upper.split("_", 1)[0] in vendors)


def _grants(entry: Mapping[str, Any]) -> list[str]:
    """`env_passthrough` names, minus every credential Hermes itself reads (TS12)."""
    from hermes.model import providers

    raw = entry.get("env_passthrough")
    names = [str(n).strip() for n in raw if str(n).strip()] if isinstance(raw, (list, tuple)) else []
    rows = providers()
    known = _VOICE_CREDENTIALS | {key.upper() for row in rows for key in row.keys}
    vendors = _VENDORS | {key.split("_", 1)[0] for key in known} | {
        row.id.upper().replace("-", "_").split("_", 1)[0] for row in rows if row.id}
    return [name for name in names if not _refused_grant(name, known, vendors)]


@dataclass(frozen=True, slots=True)
class Ran:
    stdout: str
    stderr: str


def run_command(command: str, entry: Mapping[str, Any], environ: Mapping[str, str], idle: float,
                cancel: Cancel) -> Ran:
    """Run *command* under `/bin/sh -c` until it exits; raises `CommandFailed` on a non-zero exit, on
    *idle* seconds without output, or when the call is cancelled."""
    from hermes.tools.exec import child_environ
    from hermes.tools.exec.spawn import read_some, spawn

    child = spawn(["/bin/sh", "-c", command], cwd=tempfile.gettempdir(),
                  env=child_environ(environ, _grants(entry)), merge=False)
    out_fd, err_fd = child.fd, child.err_fd if child.err_fd is not None else -1
    bufs = {out_fd: bytearray(), err_fd: bytearray()}
    sel = selectors.DefaultSelector()
    for fd in bufs:
        if fd >= 0:
            sel.register(fd, selectors.EVENT_READ)
    quiet_until = time.monotonic() + idle
    try:
        while sel.get_map() and time.monotonic() < quiet_until and not cancel.is_set:
            for key, _ in sel.select(0.05):
                chunk = read_some(key.fd)
                if chunk is None:
                    sel.unregister(key.fd)
                elif chunk:
                    bufs[key.fd] += chunk
                    quiet_until = time.monotonic() + idle
        stalled = bool(sel.get_map())
        code = None if stalled else child.wait(units.seconds(max(0.0, quiet_until - time.monotonic())))
    finally:
        sel.close()
    if code is None:
        child.kill()
    child.close()
    out, err = (bufs[fd].decode("utf-8", "replace") for fd in (out_fd, err_fd))
    if code is None or code != 0:
        raise CommandFailed(code, out, err)
    return Ran(out, err)
