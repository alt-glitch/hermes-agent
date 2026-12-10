"""The one scan of `hermes` argv: which profile, which top-level command, whether help was asked.

`scan()` is total: it never raises and never prints. It reads only the root's options and the
top-level command names from the table root, so it imports no command's rows.

The `-p`/`--profile` rules are kept exactly because users' scripts depend on them: the flag counts anywhere before `--` and before `mcp add ... --args` (whose argv belongs to
the MCP server). Every spelling goes through the kernel's one name parser (`ProfileId.parse`):
`--profile=NAME` that is not a name is refused (exit 2); a `-p` value that is not one is refused
only when it comes before the command word and does not look like another tool's option
(`no:xdist`, `--flag`), else it stays in argv for argparse to report. The command word is found with argparse's own rules for
root options: exact flags, `--flag=value`, unique `--prefix` abbreviations, `-xVALUE` and short
clusters, negative numbers and words with spaces as positionals.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from hermes.cli import table
from hermes.cli.spec import Arg

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Final

PROFILE_FLAGS: Final = ("--profile", "-p")
SESSION_FLAGS: Final = frozenset({"-c", "--continue", "-r", "--resume"})
_NEGATIVE_NUMBER: Final = re.compile(r"^-\d+$|^-\d*\.\d+$")


class Invocation(NamedTuple):
    """argv as the entry routes it.

    `profile`: the `-p` value, canonical (stripped, lowercased), or None. `profile_refused`: a
    `-p` value that cannot be a profile name, rejected with exit 2. `command_path`: the top-level command
    argparse will route to (an alias resolved to its name), or () when there is none or the word
    is not a built-in command (`command_word` keeps it). `rest`: argv without the `-p` flag,
    which is what argparse parses. `root_options`: root flags given before the command (they
    change what a command does, so a new command handler takes none), each named by the option
    string it resolves to (`--mod` is `--model`, `-wz` is `-w`, `-z`). `help`: a token before `--`
    that argparse may read as help."""

    argv: tuple[str, ...]
    profile: str | None
    profile_refused: str | None
    command_path: tuple[str, ...]
    command_word: str | None
    rest: tuple[str, ...]
    root_options: tuple[str, ...]
    help: bool

    @property
    def session_flags(self) -> bool:
        """-c/-r name a session to resume in the chat REPL."""
        return any(token in SESSION_FLAGS for token in self.argv)


def _root_arity() -> dict[str, str]:
    """Each root option string -> '0' (no value), '1' (one value) or '?' (an optional value)."""
    arity = {"-h": "0", "--help": "0"}
    for argument in table.ROOT.arguments:
        if isinstance(argument, Arg) and argument.flags[0].startswith("-"):
            action, nargs = argument.options.get("action", "store"), argument.options.get("nargs")
            kind = "0" if action in ("store_true", "store_false", "store_const", "count", "help", "version") \
                else "?" if nargs == "?" else "1"
            arity.update(dict.fromkeys(argument.flags, kind))
    return arity


def _top_words() -> dict[str, str]:
    return {word: row.name for row in table.COMMANDS for word in (row.name, *row.aliases)}


def _inside_mcp_add_args(argv: list[str], index: int) -> bool:
    try:
        argv.index("add", argv.index("mcp", 0, index) + 1, index)
    except ValueError:
        return False
    return True


def _profile_name(raw: str) -> str | None:
    """The canonical profile name *raw* spells, by the kernel's one name parser, or None."""
    from hermes.core.home import InvalidProfileName, ProfileId

    try:
        return ProfileId.parse(raw).name
    except InvalidProfileName:
        return None


def scan_profile(argv: list[str], arity: dict[str, str]) -> tuple[str | None, int, int | None, str | None]:
    """(profile, tokens consumed, index, refused) for the `-p`/`--profile` flag in *argv*."""
    i, saw_command = 0, False
    while i < len(argv):
        arg = argv[i]
        if arg == "--" or (arg == "--args" and _inside_mcp_add_args(argv, i)):
            break
        if arg in PROFILE_FLAGS and i + 1 < len(argv):
            raw = argv[i + 1]
            name = _profile_name(raw)
            if name is not None:
                return name, 2, i, None
            refused = not saw_command and not (raw.startswith("-") or ":" in raw)
            return None, 0, None, raw if refused else None
        if arg.startswith("--profile="):
            raw = arg.split("=", 1)[1]
            name = _profile_name(raw)
            return (name, 1, i, None) if name is not None else (None, 0, None, raw)
        kind = arity.get(arg)
        takes_value = "=" not in arg and i + 1 < len(argv) and (
            kind == "1" or (kind == "?" and not argv[i + 1].startswith("-")))
        if not takes_value and not arg.startswith("-"):
            saw_command = True
        i += 2 if takes_value else 1
    return None, 0, None, None


def _is_positional(token: str, arity: dict[str, str]) -> bool:
    """argparse's `_parse_optional` answering 'positional' for a root-level token."""
    if not token or token[0] != "-" or token == "-":
        return True
    flag = token.partition("=")[0]
    if token in arity or flag in arity:
        return False
    if token[1] == "-":
        matched = any(option.startswith(flag) for option in arity)
    else:
        matched = token[:2] in arity or any(option.startswith(flag) for option in arity)
    if matched:
        return False
    return bool(_NEGATIVE_NUMBER.match(token)) or " " in token


def _long_option(flag: str, arity: dict[str, str]) -> str | None:
    if flag in arity:
        return flag
    matches = [option for option in arity if option.startswith(flag)]
    return matches[0] if len(matches) == 1 else None


def _values_taken(token: str, following: list[str], arity: dict[str, str]) -> int:
    """How many of the following tokens a root option *token* consumes."""
    if token.startswith("--"):
        flag, eq, _ = token.partition("=")
        kind, explicit = arity.get(_long_option(flag, arity) or "", "0"), bool(eq)
    else:  # -x, -xVALUE, -x=VALUE, or a cluster of no-value flags ending in one that may take a value
        kind, explicit = "0", False
        for position in range(1, len(token)):
            kind = arity.get("-" + token[position], "0")
            if kind != "0":
                explicit = position + 1 < len(token)
                break
    if explicit or kind == "0" or not following:
        return 0
    return 1 if _is_positional(following[0], arity) else 0


def _help_token(token: str) -> bool:
    if token.startswith("--"):
        return len(token) > 2 and "--help".startswith(token.partition("=")[0])
    return token.startswith("-") and "h" in token[1:]


def _flags_named(token: str, arity: dict[str, str]) -> list[str]:
    """The root option strings a token names: an abbreviation resolved, a short cluster split."""
    if token.startswith("--"):
        return [_long_option(token.partition("=")[0], arity) or token]
    named = []
    for char in token[1:]:
        named.append("-" + char)
        if arity.get("-" + char, "0") != "0":
            break
    return named


def scan(argv: list[str] | tuple[str, ...]) -> Invocation:
    args = list(argv)
    arity = _root_arity()
    profile, consumed, index, refused = scan_profile(args, arity)
    rest = args if index is None else args[:index] + args[index + consumed:]
    i, word, options, after_dashes = 0, None, [], False
    while i < len(rest):
        token = rest[i]
        if not after_dashes and token == "--":
            after_dashes = True
        elif after_dashes or _is_positional(token, arity):
            word = token
            break
        else:
            options += [flag for flag in _flags_named(token, arity) if flag not in ("-h", "--help")]
            i += _values_taken(token, rest[i + 1:], arity)
        i += 1
    dashes = rest.index("--") if "--" in rest else len(rest)
    command = _top_words().get(word) if word is not None else None
    return Invocation(tuple(args), profile, refused, (command,) if command else (), word, tuple(rest),
                      tuple(options), any(_help_token(t) for t in rest[:dashes]))
