"""Slash commands that are a `hermes` subcommand's own: `/curator`, `/kanban` and the terminal's `/mcp`.

`main` ran the subcommand's handler set in-process and answered with what it printed (its CLI
`_handle_curator_command`/`_handle_kanban_command`, its gateway's, and its terminal UI through a private CLI).
Here the host runs `hermes <subcommand> ...` for its profile as the desktop's maintenance verbs do
(`rpc.handlers.maintenance.perform`: no input, so a question reads as declined, as in `main`'s gateway),
so the command table, the parser and every printed line stay the CLI's own.
"""

import re
import shlex
from collections.abc import Sequence
from typing import Protocol

from hermes.slash.reply import Call, Host, Reply

USAGE_ERROR = 2   # argparse's exit status for a usage error
# `hermes` takes `-p NAME`/`--profile NAME`/`--profile=NAME` anywhere in its argv before `--` (cli/argv.py
# `scan_profile`), so a slash command's own words must never reach it as one: the command runs for this profile.
PROFILE_FLAGS = ("-p", "--profile")
PROFILE_REFUSED = ("hermes {command}: error: unrecognized arguments: {words}\n"
                   "A slash command runs for this profile; for another, run `hermes -p <name> {command} ...` in a "
                   "terminal.")
# Board verbs that print until they are interrupted (`main`'s slash waited on them forever).
FOLLOWING = ("watch", "tail")
FOLLOWS = ("/kanban {verb} follows the board until it is stopped, so it would never answer here. Run "
           "`hermes kanban {verb} ...` in a terminal to follow it.")


class RunsHermes(Host, Protocol):
    def hermes(self, *argv: str) -> tuple[int, str]:
        """Run `hermes <argv>` for this host's profile: (its exit status, what it printed); `USAGE_ERROR` and
        `profile_refusal(argv)` instead when argv would choose another profile."""
        ...


class ChatKanban(RunsHermes, Protocol):
    """A chat that a card created from it can report back to."""

    def subscribe(self, task: str, board: str | None) -> bool:
        """Subscribe this chat to *task*'s notifications (notify and wake), as `main`'s gateway does after a
        create; False when the profile turned that off or the chat cannot be reached again."""
        ...


def curator(call: Call[RunsHermes]) -> Reply:
    """`/curator [subcommand]`: `hermes curator`, status by default (`main`: `cli_main(tokens or ["status"])`)."""
    try:
        tokens = shlex.split(call.args) or ["status"]
    except ValueError as error:
        return Reply.say(call.host.strings("cli.commands.curator.failed", error=error))
    return Reply.say(call.host.hermes("curator", *tokens)[1].rstrip())


def mcp(call: Call[RunsHermes]) -> Reply:
    """`/mcp` in the terminal UI and the desktop: the configured servers (`hermes mcp list`). `main`'s REPL opens an
    interactive picker; with no terminal to draw it in (its terminal UI's private CLI) it prints this list."""
    return Reply.say(call.host.hermes("mcp", "list")[1].rstrip())


def profile_refusal(argv: Sequence[str]) -> str | None:
    """The usage error for *argv* (`<command> <words>...`) when its words carry a profile flag `hermes` would read
    as choosing another profile; None when it may run. Every `RunsHermes.hermes` checks it before it runs."""
    words: list[str] = []
    for index, token in enumerate(argv):
        if token == "--":
            break
        if token in PROFILE_FLAGS:
            words.extend(argv[index:index + 2])
        elif token.startswith("--profile="):
            words.append(token)
    return PROFILE_REFUSED.format(command=argv[0], words=" ".join(words)) if words else None


# `main`'s curated block for a bare `/kanban` (hermes_cli/kanban.py `_SLASH_KANBAN_HELP`) instead of argparse's tree.
KANBAN_HELP = """\
**/kanban** — manage the shared task board.

Common subcommands:
  `list` (alias `ls`)   List tasks on the current board
  `show <id>`           Task details + comments + events
  `stats`               Per-status / per-assignee counts
  `create <title>…`     Create a task (auto-subscribes you to events)
  `comment <id> <msg>`  Append a comment
  `attach <id> <path>`  Attach a local file; `attachments <id>` to list
  `complete <id>…`      Mark task(s) done
  `request-review <id>` Enter first-class review; `request-changes <id> <reason>` returns an active review to its \
implementer
  `block <id> [reason]` Mark blocked; `schedule <id> [reason]` parks time-delay work (with --until, the dispatcher \
wakes it at the deadline); `unblock <id>` to revive
  `assign <id> <profile>`  Reassign
  `boards list`         Show all boards
  `assignees`           Known profiles + counts
  `context <id>`        Full worker-context dump
  `runs <id>`           Attempt history
  `log <id>`            Worker log

Run `/kanban <subcommand> -h` for arguments. Read-only commands are safe while an agent is running."""
_CREATED = re.compile(r"Created\s+(t_[0-9a-f]+)\b")


def _tokens(args: str) -> list[str]:
    """`main`'s split: POSIX words, a fully wrapping pair of quotes taken off a word."""
    return [word[1:-1] if len(word) >= 2 and word[0] == word[-1] and word[0] in "'\"" else word
            for word in shlex.split(args)]


def _board_option(word: str) -> bool:
    """`--board` as `hermes kanban`'s parser reads it: in full or any prefix of it (argparse abbreviations)."""
    return len(word) > 2 and "--board".startswith(word)


def _action(tokens: list[str]) -> tuple[str | None, str | None]:
    """(the board, the action verb): leading `--board <b>`/`--board=<b>` options (or their abbreviations) and a
    `--`, then the verb."""
    board, words = None, iter(tokens)
    for word in words:
        flag, equals, value = word.partition("=")
        if _board_option(flag) and equals:
            board = value
        elif _board_option(word):
            board = next(words, board)
        elif word != "--":
            return board, word
    return board, None


def _forces(token: str) -> bool:
    """`--force` as `daemon`'s parser reads it: in full or abbreviated past `--failure-limit` (argparse prefixes)."""
    return token.startswith("--fo") and "--force".startswith(token)


def _kanban(host: RunsHermes, tokens: list[str]) -> str:
    """`main`'s `run_slash`: the curated help for a bare or help request, a usage error marked as one (in
    `hermes kanban`'s own words, which `main`'s CLI prints too), else everything it printed (or "(no output)")."""
    if not tokens or tokens[0] in {"help", "--help", "-h", "?"}:
        return KANBAN_HELP
    verb = _action(tokens)[1]
    if verb in FOLLOWING or (verb == "daemon" and any(_forces(token) for token in tokens)):
        return FOLLOWS.format(verb=verb)
    status, text = host.hermes("kanban", *tokens)
    text = text.rstrip()
    if status == USAGE_ERROR:
        return f"⚠ /kanban usage error\n{text}" if text else "⚠ /kanban usage error"
    return text or "(no output)"


def kanban(call: Call[RunsHermes]) -> Reply:
    """`/kanban [subcommand]` in a terminal: the board's own command, as `main`'s CLI runs it."""
    try:
        tokens = _tokens(call.args)
    except ValueError as error:
        return Reply.say(call.host.strings("cli.commands.kanban.failed", error=error))
    return Reply.say(_kanban(call.host, tokens))


CHAT_LIMIT = 3800   # `main`'s gateway: messages have practical length caps


def kanban_chat(call: Call[ChatKanban]) -> Reply:
    """`/kanban` in a chat (`main`'s gateway `_handle_kanban_command`): a card created here subscribes this chat to
    its events, and a long listing is cut at `CHAT_LIMIT` characters."""
    t = call.host.strings
    try:
        tokens = _tokens(call.args)
    except ValueError as error:
        return Reply.say(t("gateway.kanban.error_prefix", error=error))
    board, action = _action(tokens)
    output = _kanban(call.host, tokens)
    created = _CREATED.search(output) if action == "create" else None
    if created and call.host.subscribe(created.group(1), board):
        output = output.rstrip() + "\n" + t("gateway.kanban.subscribed_suffix", task_id=created.group(1))
    if len(output) > CHAT_LIMIT:
        output = output[:CHAT_LIMIT] + "\n" + t("gateway.kanban.truncated_suffix")
    return Reply.say(output or t("gateway.kanban.no_output"))
