"""``.env``: one grammar for reading and writing secrets.

The grammar is python-dotenv's, read by python-dotenv's own parser (as `main` reads it): ``[export ]NAME=value``,
``#`` comments, single- or double-quoted values that may span lines, unquoted values that end at
`` #``. The last assignment of a name wins.

``${NAME}`` and ``${NAME:-default}`` expand in unquoted and double-quoted values, never in
single-quoted ones; the writer single-quotes any value holding ``$``, so a written value always
reads back as written (ENV-ROUNDTRIP). An edit replaces only the assignment it changes: every
other byte of the file stays.
"""

import io
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from dotenv.parser import parse_stream

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Characters no .env value can hold: line breaks end the assignment (python-dotenv and
# str.splitlines readers split on NEL/LS/PS too) and os.environ cannot hold NUL.
UNWRITABLE = re.compile("[\r\n\x00\x85\u2028\u2029]")

_VARIABLE = re.compile(r"\$\{(?P<name>[^}:]*)(?::-(?P<default>[^}]*))?\}")


# Runtime controls are never settings that an interactive prompt may persist.
_WRITE_DENIED = frozenset({
    "BASH_ENV", "BROWSER", "CLASSPATH", "COPILOT_CLI_PATH", "DYLD_FALLBACK_FRAMEWORK_PATH",
    "DYLD_FALLBACK_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH", "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "EDITOR",
    "ENV", "EXINIT", "GATEWAY_STATUS_REPORT_URL", "GIT_ASKPASS", "GIT_DIR", "GIT_EDITOR", "GIT_EXEC_PATH",
    "GIT_EXTERNAL_DIFF", "GIT_PAGER", "GIT_PROXY_COMMAND", "GIT_SEQUENCE_EDITOR", "GIT_SHELL", "GIT_SSH",
    "GIT_SSH_COMMAND", "GIT_TEMPLATE_DIR", "GOFLAGS", "HERMES_ACCEPT_HOOKS", "HERMES_CONFIG", "HERMES_CONFIG_PATH",
    "HERMES_COPILOT_ACP_ARGS", "HERMES_COPILOT_ACP_COMMAND", "HERMES_CRON_SESSION", "HERMES_ENV", "HERMES_ENV_PATH",
    "HERMES_EXEC_ASK", "HERMES_GATEWAY_SESSION", "HERMES_HOME", "HERMES_INSTALL_STATE_DIR", "HERMES_INTERACTIVE",
    "HERMES_MANAGED_DIR", "HERMES_OPTIONAL_MCPS", "HERMES_POOL_CLAIM_SECRET", "HERMES_PROFILE",
    "HERMES_REDACT_SECRETS", "HERMES_SESSION_KEY", "HERMES_SESSION_PLATFORM", "HERMES_SINGLE_QUERY_SESSION",
    "HERMES_YOLO_MODE", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "LD_AUDIT", "LD_DEBUG", "LD_LIBRARY_PATH",
    "LD_PRELOAD", "MANPAGER", "NODE_OPTIONS", "NODE_PATH", "PAGER", "PATH", "PERL5LIB", "PERL5OPT", "PERLLIB",
    "PROMPT_COMMAND", "PYTHONBREAKPOINT", "PYTHONCASEOK", "PYTHONEXECUTABLE", "PYTHONHOME", "PYTHONNOUSERSITE",
    "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "RUBYLIB", "RUBYOPT", "RUSTFLAGS", "SHELL", "SSH_ASKPASS",
    "SUDO_ASKPASS", "VIMINIT", "VISUAL", "ZDOTDIR", "_JAVA_OPTIONS",
})
_WRITE_DENIED_PREFIXES = ("LD_", "DYLD_", "GIT_CONFIG_")


def write_denied(name: str) -> bool:
    """Match the execution and policy controls even on case-insensitive hosts."""
    key = name.upper()
    return key in _WRITE_DENIED or key.startswith(_WRITE_DENIED_PREFIXES)


@dataclass(frozen=True, slots=True)
class Assignment:
    name: str
    value: str | None  # None: a bare ``NAME`` line with no ``=``
    literal: bool  # single-quoted: never expanded
    start: int  # span of the whole assignment in the text, line break included
    end: int


def _tokenize(text: str) -> list[Assignment]:
    """The assignments python-dotenv reads in *text*, each with its span (comments, blank lines and lines it
    cannot read are skipped, as it skips them)."""
    out: list[Assignment] = []
    pos = 0
    for binding in parse_stream(io.StringIO(text)):
        original = binding.original.string
        start, pos = pos, pos + len(original)
        if binding.key is None or binding.error:
            continue
        lead = len(original) - len(original.lstrip())
        # python-dotenv does not say how a value was quoted; single quotes mean "never expand".
        _, eq, after = original[lead:].partition("=")
        literal = bool(eq) and after.lstrip(" \t").startswith("'")
        out.append(Assignment(binding.key, binding.value, literal, start + lead, pos))
    return out


def decode(raw: bytes) -> str:
    """The text of ``.env`` bytes: a BOM picks the codec, else UTF-8, else Latin-1; NULs dropped."""
    for bom, codec in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if raw.startswith(bom):
            text = raw[len(bom):].decode(codec, "replace")
            break
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
    return text.replace("\x00", "")


def quote(value: str) -> str:
    """How the writer spells ``value``: bare when nothing in it is special, double quotes for
    spaces, ``#`` and quotes (as older Hermes wrote, and shells read), single quotes when it holds
    ``$`` so it is never expanded."""
    if UNWRITABLE.search(value):
        raise ValueError("a .env value cannot hold a line break or NUL")
    if "$" in value:
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if value and not any(c in value for c in "#'\"") and not any(c.isspace() for c in value):
        return value
    if not value:
        return ""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class EnvFile:
    """A ``.env`` text and the assignments it holds. Names compare case-insensitively when
    ``fold_case`` (Windows environments do)."""

    def __init__(self, text: str = "", *, fold_case: bool = False) -> None:
        self.text = text
        self._fold = fold_case
        self._assignments = _tokenize(text)

    @classmethod
    def parse(cls, raw: bytes, *, fold_case: bool = False) -> EnvFile:
        return cls(decode(raw), fold_case=fold_case)

    @property
    def assignments(self) -> tuple[Assignment, ...]:
        """Every assignment in file order, duplicates and bare names included."""
        return tuple(self._assignments)

    def _key(self, name: str) -> str:
        return name.upper() if self._fold else name

    @property
    def raw(self) -> dict[str, str]:
        """Each name's last value as written, ``${..}`` unexpanded; bare names omitted."""
        out: dict[str, str] = {}
        for a in self._assignments:
            if a.value is not None:
                out[a.name] = a.value
        return out

    def get(self, name: str) -> str | None:
        last = next((a for a in reversed(self._assignments)
                     if a.value is not None and self._key(a.name) == self._key(name)), None)
        return None if last is None else last.value

    def resolve(self, env: Mapping[str, str]) -> dict[str, str]:
        """Every name's value with ``${NAME}`` / ``${NAME:-default}`` expanded; a name the file
        set earlier wins over ``env`` (python-dotenv's override)."""
        out: dict[str, str] = {}

        def lookup(match: re.Match[str]) -> str:
            name, default = match["name"], match["default"]
            found = out.get(name, env.get(name))
            return found if found is not None else (default or "")

        for a in self._assignments:
            if a.value is not None:
                out[a.name] = a.value if a.literal else _VARIABLE.sub(lookup, a.value)
        return out

    def local_values(self) -> dict[str, str]:
        """Assignments independent of the process environment, including through earlier aliases.

        Even a reference with a fallback can take a different value if the process sets the name.
        Check at the point of use, before a later line can replace that name.
        """
        local: dict[str, str] = {}
        for a in self._assignments:
            if a.value is None:
                continue
            if a.literal:
                local[a.name] = a.value
            elif all(m["name"] in local for m in _VARIABLE.finditer(a.value)):
                local[a.name] = _VARIABLE.sub(lambda m: local[m["name"]], a.value)
            else:
                local.pop(a.name, None)
        return local

    def normalize(self) -> None:
        """Trim outside assignments on explicit migration. Keep quoted values
        intact, including indentation and line breaks in multiline secrets.
        """
        parts: list[str] = []
        start = 0
        for entry in self._assignments:
            end = entry.end
            line = self.text[entry.start:end]
            indent = self.text[start:entry.start]
            parts.append(indent.rstrip(" \t"))
            ending = "\r\n" if line.endswith("\r\n") else "\n"
            parts.append(line.rstrip() + ending)
            start = end
        parts.append(self.text[start:])
        text = "".join(parts)
        if text == self.text:
            return

        def values(rows: list[Assignment]) -> list[tuple[str, str | None, bool]]:
            return [(row.name, row.value, row.literal) for row in rows]

        normalized = _tokenize(text)
        if values(normalized) == values(self._assignments):
            self.text, self._assignments = text, normalized

    def set(self, name: str, value: str) -> None:
        """Make ``name`` read back as ``value``: its last assignment is replaced in place, or a
        line is appended. Earlier duplicates stay (later lines may expand them)."""
        if not NAME.fullmatch(name):
            raise ValueError(f"Invalid environment variable name: {name!r}")
        line = f"{name}={quote(_clean(name, value))}"
        matches = [a for a in self._assignments if self._key(a.name) == self._key(name)]
        text = self.text
        if matches:
            last = matches[-1]
            tail = text[last.start:last.end]
            ending = tail[len(tail.rstrip("\r\n")):] if tail.endswith(("\n", "\r")) else ""
            text = text[:last.start] + line + ending + text[last.end:]
        else:
            newline = "\r\n" if "\r\n" in text and "\n" not in text.replace("\r\n", "") else "\n"
            if text and not text.endswith(("\n", "\r")):
                text += newline
            text += line + newline
        self._replace(text)

    def delete(self, name: str) -> bool:
        """Remove every assignment of ``name`` (whole multi-line values included)."""
        matches = [a for a in self._assignments if self._key(a.name) == self._key(name)]
        if not matches:
            return False
        text = self.text
        for a in reversed(matches):
            line = text.rfind("\n", 0, a.start) + 1
            start = line if not text[line:a.start].strip() else a.start
            text = text[:start] + text[a.end:]
        self._replace(text)
        return True

    def comment_out(self, names: frozenset[str], note: str) -> int:
        """Turn every line that assigns one of *names* into a comment, `# {note}: <the line>` (the value stays
        readable, nothing is deleted); the number of assignments commented."""
        wanted = {self._key(n) for n in names}
        matches = [a for a in self._assignments if self._key(a.name) in wanted]
        text = self.text
        for a in reversed(matches):
            line = text.rfind("\n", 0, a.start) + 1
            body = text[line:a.end]
            ending = body[len(body.rstrip("\r\n")):]
            commented = "".join(f"# {note}: {part.rstrip()}\n" for part in body.rstrip("\r\n").splitlines())
            text = text[:line] + commented.removesuffix("\n") + (ending or "") + text[a.end:]
        if matches:
            self._replace(text)
        return len(matches)

    def render(self) -> bytes:
        return self.text.encode("utf-8")

    def _replace(self, text: str) -> None:
        self.text = text
        self._assignments = _tokenize(text)


_CREDENTIAL_SUFFIXES: Final = ("_API_KEY", "_TOKEN", "_SECRET", "_KEY")


def _clean(name: str, value: str) -> str:
    """What a write stores (`main` 0368a44b60): a credential loses every C0 control and DEL (a key
    pasted with a NUL, a tab or a newline inside it); any other value loses only CR and LF."""
    if name.upper().endswith(_CREDENTIAL_SUFFIXES):
        return "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127)
    return value.replace("\n", "").replace("\r", "")

