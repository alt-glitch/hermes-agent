"""A command's `sudo` given its password on stdin (`main` terminal_backends/sudo.py `_transform_sudo_command`).

Commands run with no terminal, so `sudo` cannot ask for a password ("a terminal is required"). With a password
configured (`SUDO_PASSWORD`), every `sudo` the command runs at a command position becomes `sudo -S -p ''` and one
password line per such `sudo` is put ahead of the command's stdin: `sudo -S` reads exactly one line, the rest of
stdin goes on to the command (e9742e202f: never on the command line, where `ps` and the transcript would show it).
The password is masked by its exact value in everything the command prints (84c79670f8).

Where `sudo` stands is read with the approval scanner's shell parser (`approval.detect.lexer`): the command line,
its lists, pipelines, groups, compound bodies and command substitutions; never a word inside quotes or a heredoc,
an expansion, a backquoted substitution or code handed to another shell, whose quoting this rewrite cannot see
into.
"""

import posixpath
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from hermes.tools.approval.detect.lexer import Cmd, Limits, Script, parse

_OPTION = " -S -p ''"
_NOT_LITERAL = frozenset("$`*?[]~<>{}")
_ENV_VALUE_OPTIONS = frozenset({"-u", "--unset", "-C", "--chdir", "-a", "--argv0"})
_ENV_FLAGS = frozenset({"-i", "--ignore-environment", "-0", "--null", "-v", "--debug"})
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_BUDGET = 1_000_000


@dataclass(frozen=True, slots=True)
class Piped:
    """A command rewritten for its password: what runs, and the lines that go ahead of its stdin."""

    command: str
    stdin: bytes


def _sudo_index(cmd: Cmd) -> int | None:
    """The index of the `sudo` word *cmd* runs (itself, or after `env`'s options and assignments), if literal."""
    words, index = cmd.words, 0
    if not words:
        return None
    if posixpath.basename(words[0].value) == "env" and _literal(words[0].raw):
        index, options, operand = 1, True, False
        while index < len(words):
            word = words[index].value
            if operand:
                operand = False
            elif options and word in ("-", "--"):
                options = False
            elif options and word in _ENV_VALUE_OPTIONS:
                operand = True
            elif options and (word in _ENV_FLAGS or any(word.startswith(o + "=") for o in _ENV_VALUE_OPTIONS
                                                       if o.startswith("--"))
                              or any(word.startswith(o) and len(word) > 2 for o in ("-u", "-C", "-a"))):
                pass
            elif options and word.startswith("-"):
                return None
            elif _ASSIGNMENT.match(word):
                options = False
            else:
                break
            index += 1
        if index >= len(words):
            return None
    word = words[index]
    return index if posixpath.basename(word.value) == "sudo" and _literal(word.raw) and not word.dynamic else None


def _literal(raw: str) -> bool:
    return not any(char in _NOT_LITERAL for char in raw)


def _scripts(script: Script, source: str) -> Iterator[Script]:
    """*script* and the command and process substitutions in it (`$(...)`, `<(...)`), which share its text; not a
    backquoted one, whose text is unquoted first, nor code handed to another shell."""
    yield script
    for inner in script.nested:
        if inner.source == source and not inner.carrier:
            yield from _scripts(inner, source)


def rewrite(command: str) -> tuple[str, int]:
    """*command* with ` -S -p ''` after every `sudo` it runs at a command position, and how many there are."""
    ends: list[int] = []
    for cmd in (cmd for script in _scripts(parse(command, Limits(_BUDGET)), command) for cmd in script.cmds):
        if cmd.data or (index := _sudo_index(cmd)) is None:
            continue
        at = cmd.start
        for word in (*cmd.assigns, *cmd.words[:index + 1]):
            found = command.find(word.raw, at, cmd.end)
            if found < 0:
                break
            at = found + len(word.raw)
        else:
            ends.append(at)
    for end in sorted(ends, reverse=True):
        command = command[:end] + _OPTION + command[end:]
    return command, len(ends)


def piped(command: str, environ: Mapping[str, str]) -> Piped | None:
    """*command* with the configured password piped to each of its `sudo`s, or None (no `sudo`, or no password
    configured: it runs as written and fails plainly, as in `main`)."""
    password = environ.get("SUDO_PASSWORD")
    if password is None:
        return None
    rewritten, count = rewrite(command)
    if not count:
        return None
    return Piped(rewritten, ((password + "\n") * count).encode("utf-8", "surrogateescape"))


def secrets(environ: Mapping[str, str]) -> tuple[str, ...]:
    """The password to mask by its exact value in a command's output, however short (`main` 84c79670f8, 6d12650ab6:
    `sudo -S` leaves its line on stdin when sudo's timestamp is fresh, and whatever reads stdin next prints it)."""
    password = environ.get("SUDO_PASSWORD")
    return (password,) if password else ()
