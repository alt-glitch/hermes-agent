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

import enum
import logging
import os
import posixpath
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from hermes.core.paths import user_home
from hermes.tools.approval.detect.lexer import Cmd, Limits, Script, parse
from hermes.tools.questions.types import Secret, SecretReply
from hermes.tools.registry.types import ToolContext

_OPTION = " -S -p ''"
_NOT_LITERAL = frozenset("$`*?[]~<>{}")
_ENV_VALUE_OPTIONS = frozenset({"-u", "--unset", "-C", "--chdir", "-a", "--argv0"})
_ENV_FLAGS = frozenset({"-i", "--ignore-environment", "-0", "--null", "-v", "--debug"})
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_BUDGET = 1_000_000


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


# Where a person is at the keyboard to type a password (`main` prompts only with a UI callback or
# HERMES_INTERACTIVE, never in a delegated child (081cdd9911) or `chat -q`; a messaging platform never asks).
_LOCAL = frozenset({"cli", "tui", "desktop"})
logger = logging.getLogger(__name__)
_CACHE = "exec.sudo"   # ConversationState.extra: the password typed in this conversation (`main` de03a332f7)
_PROMPT = ("The command below runs sudo and needs your password. It is kept in memory for this conversation and "
           "passed to sudo on its input, never to the model (the command's output still goes to it). Leave it "
           "empty to run without a password.\n\n{command}")
# `main`'s headless failures (`_SUDO_HEADLESS_FAILURES`) and wrong-password lines (`_SUDO_WRONG_PASSWORD_RE`: sudo
# 1.9 counts attempts, sudo-rs words it its own way; anchored at a line start so a quoted log line is not one).
HEADLESS = ("sudo: a password is required", "sudo: no tty present", "sudo: a terminal is required")
_WRONG = re.compile(
    r"^[ \t]*(?:\[sudo[^\]\n]*\][^\n]*?:[ \t]*)?"
    r"(?:sudo(?:-rs)?:[ \t]*(?:(?:maximum[ \t]+)?\d+[ \t]+)?"
    r"(?:incorrect (?:password|authentication) attempts?|authentication failed)"
    r"|(?:sudo(?:-rs)?:[ \t]*)?(?:sorry|authentication failed), try again)",
    re.IGNORECASE | re.MULTILINE)
_CLEARED = ("\n\n⚠️ Sudo authentication failed — cached password cleared. You will be prompted again on the next "
            "sudo command.")


class Source(enum.Enum):
    CONFIGURED = "configured"   # SUDO_PASSWORD: the operator's choice, never dropped
    TYPED = "typed"             # asked of the person in this conversation (cached)


@dataclass(frozen=True, slots=True)
class Piped:
    """A command rewritten for its password: what runs, the lines that go ahead of its stdin, where the password
    came from."""

    command: str
    stdin: bytes
    source: Source


def _can_ask(ctx: ToolContext) -> bool:
    return ctx.ask is not None and not ctx.oneshot and not ctx.delegated and ctx.platform in _LOCAL


def piped(command: str, ctx: ToolContext, nopasswd: Callable[[], bool]) -> Piped | None:
    """*command* with a password piped to each of its `sudo`s, or None: it runs as written (no `sudo`; sudo needs
    no password there (*nopasswd*: `sudo -n true` succeeded, checked only before asking, `main` ab6c629ccc); or no
    password and nobody to ask, so it fails plainly as in `main`). The password: SUDO_PASSWORD, else the one typed in
    this conversation, else one asked of the person now (cached when given)."""
    rewritten, count = rewrite(command)
    if not count:
        return None
    password, source = ctx.environ.get("SUDO_PASSWORD"), Source.CONFIGURED
    if password is None:
        password, source = ctx.state.extra.get(_CACHE), Source.TYPED
    if password is None and _can_ask(ctx) and ctx.ask is not None and not nopasswd():
        reply = ctx.ask(Secret("sudo password", _PROMPT.format(command=command)))
        if isinstance(reply, SecretReply) and reply.value:
            password = ctx.state.extra[_CACHE] = reply.value
    if password is None:
        return None
    return Piped(rewritten, ((password + "\n") * count).encode("utf-8", "surrogateescape"), source)


def note_sent(backend: str, ctx: ToolContext) -> None:
    """`main`'s warning, once per backend in a conversation (sudo_password_note.py): programs there can read it."""
    key = f"exec.sudo.noted:{backend}"
    if not ctx.state.extra.get(key):
        ctx.state.extra[key] = True
        logger.warning("The sudo password is sent to the %s terminal backend, where programs running in it can read "
                       "it. Use a password that is only valid there, or passwordless sudo in that environment's image, "
                       "rather than the password of the machine running Hermes.", backend)


def secrets(ctx: ToolContext) -> tuple[str, ...]:
    """The passwords to mask by their exact value in a command's output, however short (`main` 84c79670f8,
    6d12650ab6: `sudo -S` leaves its line on stdin when sudo's timestamp is fresh, and whatever reads stdin next
    prints it)."""
    return tuple(p for p in (ctx.environ.get("SUDO_PASSWORD"), ctx.state.extra.get(_CACHE)) if p)


def annotated(output: str, command: str, piped: Piped | None, ctx: ToolContext) -> str:
    """*output* with `main`'s sudo notes (tools/terminal_tool_result.py `_sudo_annotations`): a typed password sudo
    rejected is forgotten (asked again next time); a sudo that failed for want of a password where nobody can type
    one gets the SUDO_PASSWORD tip."""
    if piped is not None and piped.source is Source.TYPED and _WRONG.search(output) and rewrite(command)[1]:
        ctx.state.extra.pop(_CACHE, None)
        return output + (_CLEARED if _can_ask(ctx) else "")
    if not any(failure in output for failure in HEADLESS):
        return output
    home = _shown_home(ctx)
    if ctx.oneshot or ctx.delegated:
        return (output + "\n\n💡 Tip: This session cannot prompt for a sudo password. "
                f"Add SUDO_PASSWORD to {home}/.env on the agent machine, or run the command without sudo.")
    if ctx.platform not in _LOCAL and ctx.platform != "cron":
        return output + (f"\n\n💡 Tip: To enable sudo over messaging, add SUDO_PASSWORD to {home}/.env on the agent "
                         "machine.")
    return output


def _shown_home(ctx: ToolContext) -> str:
    """The profile home as `main` spells it to a person (`display_hermes_home`): `~/...` under the user's home."""
    home, base = Path(os.fspath(ctx.home)), user_home(ctx.environ)
    if base and home.is_relative_to(base):
        return "~/" + home.relative_to(base).as_posix()
    return str(home)
