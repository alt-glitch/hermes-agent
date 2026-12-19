"""`hermes console`: a curated line REPL of `hermes` commands, not a shell (`main`'s
`hermes_cli/console_engine.py`).

A line is one command from a fixed list (`FAMILIES`, `BUILTINS`, `send`); a leading `hermes` is
dropped. Shell syntax, the commands that open an editor, a browser, a service or a conversation
(`BLOCKED_TOP`, `BLOCKED_PAIRS`) and anything unlisted are refused with one sentence. A command that
changes something asks first: on a terminal `<question> [y/N]`, otherwise the console stops with
"Confirmation required" (exit 1). After a yes, the command's own questions are answered for it
(`--yes`, `--force` where the command has them). Each command runs as `hermes <words>` for this
profile, so it prints exactly what the command prints; what it printed (stdout, then stderr) is
shown, capped at 20000 characters; a command that fails is shown on stderr.

The prompt and the banner appear only on a terminal. `help [command]`, `history`, `clear`, `exit`
and `quit` are the console's own.
"""

import argparse
import difflib
import enum
import shlex
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import IO, TYPE_CHECKING, NoReturn

from hermes.cli.commands import cron
from hermes.cli.context import Context
from hermes.cli.parser import node
from hermes.cli.spec import Arg
from hermes.store.sessions import ListedSession, SessionFilter, SessionReader, Unsupported, inspect_history

if TYPE_CHECKING:
    from hermes.core.home import Home

OUTPUT_LIMIT = 20000

# root -> its paths ("." the bare root; a leading "*" marks one that changes something), `main`'s
# `_CLI_FAMILIES` in its order.
FAMILIES: tuple[tuple[str, str], ...] = (
    ("dump", "."),
    ("debug", "*share, *delete"),
    ("prompt-size", "."),
    ("insights", "."),
    ("security", "audit"),
    ("backup", "*."),
    ("import", "*."),
    ("config", "env-path, check"),
    ("tools", "list, *enable, *disable, *post-setup"),
    ("plugins", "list, *enable, *disable, *install, *update, *remove"),
    ("skills", "browse, search, inspect, list, check, list-modified, diff, *install, *update, *audit, *uninstall, "
               "*reset, *opt-in, *opt-out, *repair-official, *snapshot export, *snapshot import, tap list, "
               "*tap add, *tap remove"),
    ("mcp", "list, catalog, test, *add, *remove, *install, *login, *reauth, *configure, *picker"),
    ("memory", "status, *off, *reset"),
    ("auth", "list, status, *reset, *priority, *refresh, *add, *remove, *logout"),
    ("pairing", "list, *approve, *revoke, *clear-pending"),
    ("webhook", "list, *subscribe, *remove, test"),
    ("hooks", "list, *test, *doctor, *revoke"),
    ("slack", "manifest"),
    ("profile", "list, show, info, *create, *use, *describe, *rename, *delete, *export, *import, *install, *update"),
    ("cron", "*create, *edit, *remove, *tick"),
    ("portal", "info, tools"),
    ("project", "list, show, *create, *add-folder, *remove-folder, *rename, *set-primary, *use, *archive, *restore, "
                "*bind-board"),
    ("kanban", "*init, boards list, *boards create, *boards rm, *boards switch, boards current, *boards rename, "
               "*boards set-workdir, *create, list, show, *assign, *reclaim, *reassign, diagnose, *link, *unlink, "
               "*claim, *comment, *complete, *edit, *block, *schedule, *unblock, *promote, *archive, stats, runs, "
               "heartbeat, assignments, context"),
    ("bundles", "list, show, *create, *delete, *reload"),
    ("checkpoints", "status, list, *prune, *clear, *clear-legacy"),
    ("curator", "status, *run, *pause, *resume, *pin, *unpin, *restore, list-archived, *archive, *prune, *backup, "
                "*rollback"),
    ("pets", "list, *install, *select, show, *off, *scale, *remove, doctor"),
)
# The families whose own questions a console yes answers (`main`: the "extracted" and "registered" ones).
_ANSWERED = frozenset(root for root, _paths in FAMILIES if root not in ("portal", "project", "kanban"))

BLOCKED_TOP = frozenset({
    "acp", "chat", "claw", "completion", "dashboard", "desktop", "fallback", "gateway", "gui", "login", "logout",
    "model", "moa", "oneshot", "proxy", "serve", "setup", "uninstall", "update", "whatsapp", "whatsapp-cloud"})
_NOT_AVAILABLE = "`{}` {} and is not available in Hermes Console."
BLOCKED_PAIRS: Mapping[tuple[str, str], str] = {
    ("config", "edit"): _NOT_AVAILABLE.format("config edit", "opens an editor"),
    ("profile", "alias"): _NOT_AVAILABLE.format("profile alias", "creates shell wrappers"),
    ("skills", "config"): _NOT_AVAILABLE.format("skills config", "is interactive"),
    ("skills", "publish"): "`skills publish` is not available in Hermes Console.",
    ("portal", "login"): _NOT_AVAILABLE.format("portal login", "is interactive"),
    ("portal", "open"): _NOT_AVAILABLE.format("portal open", "opens a browser"),
    ("kanban", "tail"): _NOT_AVAILABLE.format("kanban tail", "streams output"),
    ("kanban", "watch"): _NOT_AVAILABLE.format("kanban watch", "streams output"),
    ("kanban", "daemon"): _NOT_AVAILABLE.format("kanban daemon", "starts a service"),
    ("kanban", "dispatcher"): _NOT_AVAILABLE.format("kanban dispatcher", "starts a worker"),
    ("kanban", "swarm"): _NOT_AVAILABLE.format("kanban swarm", "starts agent work"),
    ("kanban", "decompose"): _NOT_AVAILABLE.format("kanban decompose", "starts agent work"),
    ("kanban", "specify"): _NOT_AVAILABLE.format("kanban specify", "starts agent work"),
    ("kanban", "gc"): "`kanban gc` is not available in Hermes Console.",
    ("sessions", "delete"): "`sessions delete` and `sessions prune` are not available in Hermes Console.",
    ("sessions", "prune"): "`sessions delete` and `sessions prune` are not available in Hermes Console.",
}
_SHELL_TOKENS = frozenset({"|", "||", "&", "&&", ";", ">", ">>", "<", "<<", "2>", "2>>"})


class Status(enum.Enum):
    OK = "ok"
    ERROR = "error"
    CONFIRM = "confirm_required"
    EXIT = "exit"
    CLEAR = "clear"


@dataclass(frozen=True, slots=True)
class Result:
    status: Status
    output: str = ""
    line: str = ""
    question: str = ""


class Refused(Exception):
    """A line the console will not run; the message says why."""


class _Parser(argparse.ArgumentParser):
    """A command's words read as `main`'s console reads them: a mistake is a refusal in argparse's words."""

    def error(self, message: str) -> NoReturn:
        raise Refused(f"{self.prog}: {message}")


# A command's words -> the `hermes` argv it runs (after the console's own checks on them).
type Words = Callable[[list[str]], list[str]]


@dataclass(frozen=True, slots=True)
class Command:
    path: tuple[str, ...]
    usage: str
    summary: str
    argv: Words
    question: str = ""                       # non-empty: it changes something and asks first
    answered: bool = False                   # a yes also answers the command's own questions
    strip_footer: bool = False               # `status`: without its "Run 'hermes doctor'" footer
    own: Callable[[Context[object], list[str]], str] | None = None   # done here, in `main`'s words


def split_line(line: str) -> list[str]:
    """Words as a POSIX shell splits them; on Windows a backslash is a path separator, not an escape (`main`
    #78293, #83934). Raises ValueError on an unbalanced quote."""
    if sys.platform != "win32":
        return shlex.split(line)
    return [w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w for w in shlex.split(line, posix=False)]


def _no_args(usage: str, argv: Sequence[str]) -> Words:
    def words(args: list[str]) -> list[str]:
        if args:
            raise Refused(f"Usage: {usage}")
        return list(argv)
    return words


def _bounded(prog: str, flags: tuple[str, ...], low: int, high: int, argv: Sequence[str]) -> Words:
    """`sessions list [--limit N]`, `logs [name] [-n N]`: the number read and checked as `main` reads it
    (its argparse words for a missing or non-integer value)."""
    def words(args: list[str]) -> list[str]:
        named = "/".join(flags)
        for at, word in enumerate(args):
            if word in flags:
                if at + 1 >= len(args):
                    raise Refused(f"{prog}: argument {named}: expected one argument")
                try:
                    value = int(args[at + 1])
                except ValueError:
                    raise Refused(f"{prog}: argument {named}: invalid int value: '{args[at + 1]}'") from None
                if not low <= value <= high:
                    raise Refused(f"{prog} {flags[-1]} must be between {low} and {high}")
        return [*argv, *args]
    return words


def _passing(argv: Sequence[str]) -> Words:
    return lambda args: [*argv, *args]


def _summary(path: tuple[str, ...]) -> str:
    """The command's line in its parent's list, else its description, as `main` reads its parser."""
    try:
        spec = node(path)
    except KeyError:
        return ""
    for text in (spec.help, spec.parser.get("description")):
        if isinstance(text, str) and (summary := " ".join(text.split())) and not summary.startswith("Run `hermes "):
            return summary
    return ""


def _flags(path: tuple[str, ...]) -> frozenset[str]:
    try:
        arguments = node(path).arguments
    except KeyError:
        return frozenset()
    declared = arguments.declarations() if isinstance(arguments, type) else arguments
    return frozenset(flag for item in declared if isinstance(item, Arg) for flag in item.flags)


def _logs(args: list[str]) -> list[str]:
    if "-f" in args or "--follow" in args:
        raise Refused("`logs -f` is not available in Hermes Console.")
    return _bounded("logs", ("-n", "--lines"), 1, 500, ["logs"])(args)


def _config_set(args: list[str]) -> list[str]:
    if len(args) < 2:
        raise Refused("Usage: config set <key> <value>")
    return ["config", "set", args[0], " ".join(args[1:])]


def _job_line(job: Mapping[str, object], verb: str) -> str:
    return f"{verb} job: {job.get('name') or '(unnamed)'} ({job.get('job_id') or '?'}) [{job.get('state')}]"


def _job_action(usage: str, action: str, verb: str) -> Callable[[Context[object], list[str]], str]:
    """`cron pause|run <job>`: one job, its new state in the line (`main`'s console `_cron_job_action`; a
    paused or disabled job is not run: 69b049bc4a)."""
    def act(ctx: Context[object], args: list[str]) -> str:
        if len(args) != 1:
            raise Refused(f"Usage: {usage}")
        result = cron.manage(ctx, action=action, job_id=args[0])
        if not result.get("success"):
            raise Refused(str(result.get("error") or f"Job not found: {args[0]}"))
        return _job_line(result.get("job") or {}, verb)
    return act


def _cron_resume(ctx: Context[object], args: list[str]) -> str:
    """`cron resume <job> [--at TIME | --run-now]`: a plain resume in `main`'s console words; a re-arm
    (one-shot jobs) is the CLI's own."""
    if "--at" in args or "--run-now" in args:
        if "--at" in args and "--run-now" in args:
            raise Refused("Use exactly one of --at or --run-now.")
        raise _Delegate(["cron", "resume", *args])
    return _job_action("cron resume <job>", "resume", "Resumed")(ctx, args)


# `main`'s INTERNAL_LISTING_SOURCES: the console's list and its "Listable" count leave these out.
_INTERNAL_SOURCES = ("kanban", "tool", "oneshot")
_STATS_SOURCES = ("cli", "tui", "telegram", "discord", "slack", "cron")


def _read_sessions[T](ctx: Context[object], use: Callable[[SessionReader], T], empty: T) -> T:
    """*use* on a read-only snapshot of the profile's state.db; *empty* when the profile has none (`main`'s
    console stops with a traceback there: contracts/intended/REASONS.md)."""
    try:
        with inspect_history(ctx.home.path) as reader:
            return empty if reader is None else use(reader)
    except (sqlite3.Error, Unsupported) as error:
        raise Refused(f"Could not read the session history: {error}") from None


def _sessions_list(ctx: Context[object], args: list[str]) -> str:
    """`sessions list [--limit N]`: one line per conversation, most recently active first (`main`'s console
    `_format_sessions`, not the CLI's table)."""
    parser = _Parser(prog="sessions list", add_help=False)
    parser.add_argument("--limit", type=int, default=20)
    limit = parser.parse_args(args).limit
    if not 1 <= limit <= 200:
        raise Refused("sessions list --limit must be between 1 and 200")
    rows = _read_sessions(ctx, lambda reader: reader.list_conversations(
        SessionFilter(exclude_sources=_INTERNAL_SOURCES), limit), [])
    return _session_lines(rows)


def _session_lines(rows: Sequence[ListedSession]) -> str:
    if not rows:
        return "No sessions found."
    lines = [f"{'ID':<32} {'Source':<12} {'Msgs':>5}  Title / Preview", "-" * 82]
    for row in rows:
        title = (row.title or row.preview or "").replace("\n", " ")[:60]
        lines.append(f"{row.id[:32]:<32} {(row.source or '-')[:12]:<12} {row.message_count:>5}  {title}")
    return "\n".join(lines)


def _sessions_stats(ctx: Context[object], args: list[str]) -> str:
    """`sessions stats`: every row, the listable conversations, the messages, then the rows of the main
    surfaces (`main`'s console `_sessions_stats`)."""
    if args:
        raise Refused("Usage: sessions stats")

    # `main` counts hidden rows here (its count has no hidden filter) and a source by its own name only.
    listable = SessionFilter(exclude_sources=_INTERNAL_SOURCES, include_hidden=True)

    def report(reader: SessionReader) -> list[str]:
        lines = [f"Total sessions: {reader.count(SessionFilter(listable_only=False))}",
                 f"Listable sessions: {reader.count(listable)}",
                 f"Total messages: {reader.message_total()}"]
        for source in _STATS_SOURCES:
            if count := reader.count(SessionFilter(sources=(source,), listable_only=False, local_rows=False)):
                lines.append(f"  {source}: {count}")
        return lines

    return "\n".join(_read_sessions(ctx, report, ["Total sessions: 0", "Listable sessions: 0", "Total messages: 0"]))


class _Delegate(Exception):
    """Run these words as a `hermes` command after all."""

    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        self.argv = argv


BUILTINS: tuple[Command, ...] = (
    Command(("status",), "status", "Show Hermes component status.", _no_args("status", ["status", "--all"]),
            strip_footer=True),
    Command(("version",), "version", "Show Hermes version information.", _no_args("version", ["--version"])),
    Command(("doctor",), "doctor", "Run diagnostics without auto-fix.", _no_args("doctor", ["doctor"])),
    Command(("logs",), "logs [name] [-n N]", "Show recent Hermes logs.", _logs),
    Command(("sessions", "list"), "sessions list [--limit N]", "List recent sessions.",
            _bounded("sessions list", ("--limit",), 1, 200, ["sessions", "list"]), own=_sessions_list),
    Command(("sessions", "stats"), "sessions stats", "Show session store statistics.",
            _no_args("sessions stats", ["sessions", "stats"]), own=_sessions_stats),
    Command(("config", "show"), "config show", "Show current configuration.",
            _no_args("config show", ["config", "show"])),
    Command(("config", "path"), "config path", "Print config.yaml path.", _no_args("config path", ["config", "path"])),
    Command(("cron", "list"), "cron list [--all]", "List scheduled jobs.", _passing(["cron", "list"])),
    Command(("cron", "status"), "cron status", "Show cron scheduler status.",
            _no_args("cron status", ["cron", "status"])),
    Command(("profile",), "profile", "Show active profile status.", _no_args("profile", ["profile"])),
    Command(("config", "set"), "config set <key> <value>", "Set a configuration value.", _config_set,
            "Update Hermes configuration?"),
    Command(("cron", "pause"), "cron pause <job>", "Pause a scheduled job.", _passing(["cron", "pause"]),
            "Pause this cron job?", own=_job_action("cron pause <job>", "pause", "Paused")),
    Command(("cron", "resume"), "cron resume <job>", "Resume a paused cron job.", _passing(["cron", "resume"]),
            "Resume this cron job?", own=_cron_resume),
    Command(("cron", "run"), "cron run <job>", "Run a job on the next scheduler tick.", _passing(["cron", "run"]),
            "Trigger this cron job?", own=_job_action("cron run <job>", "run", "Triggered")),
    Command(("config", "migrate"), "config migrate", "Update config with new options.",
            _no_args("config migrate", ["config", "migrate"]), "Update Hermes configuration with missing defaults?"),
    Command(("sessions", "export"), "sessions export <output> [--source SOURCE] [--session-id ID]",
            "Export sessions to JSONL.", _passing(["sessions", "export"]), "Export session data?"),
    Command(("sessions", "rename"), "sessions rename <session> <title>", "Rename a session.",
            _passing(["sessions", "rename"]), "Rename this session?"),
    Command(("sessions", "optimize"), "sessions optimize [--force]", "Optimize the session store.",
            _passing(["sessions", "optimize"]), "Optimize the session database?"),
    Command(("sessions", "repair"), "sessions repair [--check-only] [--no-backup]",
            "Repair a malformed session database schema.", _passing(["sessions", "repair"]),
            "Repair the session database?"),
)


def _family_commands() -> list[Command]:
    found: list[Command] = []
    for root, spec in FAMILIES:
        for item in (part.strip() for part in spec.split(",") if part.strip()):
            changes = item.startswith("*")
            child = () if item.lstrip("*") == "." else tuple(item.lstrip("*").split())
            path = (root, *child)
            usage = " ".join(path)
            found.append(Command(path, usage, _summary(path) or f"Run `hermes {usage}`.", _passing(path),
                                 f"Run `hermes {usage}`?" if changes else "", answered=root in _ANSWERED))
    return found


SEND = Command(("send",), "send --to <target> <message>", "Send a message to a configured platform.",
               _passing(["send"]), "Send this message?")


def _answers(path: tuple[str, ...], argv: list[str]) -> list[str]:
    """The flags a console yes adds so the command does not ask again (`main`'s `_apply_confirmed_defaults`)."""
    flags, added = _flags(path), []
    if path[:2] == ("auth", "add") and any(t in argv for t in ("api-key", "api_key")) and "--api-key" not in argv:
        raise Refused("auth add --type api-key requires --api-key in Hermes Console.")
    if "--yes" in flags and "--yes" not in argv and "-y" not in argv:
        added.append("--yes")
    if path[0] in ("import", "checkpoints") and "--force" in flags and "--force" not in argv:
        added.append("--force")
    if path[:2] == ("plugins", "install") and not {"--enable", "--no-enable"} & set(argv) and "--no-enable" in flags:
        added.append("--no-enable")
    return [*argv, *added]


def _footerless(text: str) -> str:
    lines = text.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) < 2 or not (lines[-2].strip().startswith("Run 'hermes doctor'")
                              and lines[-1].strip().startswith("Run 'hermes setup'")):
        return text.rstrip()
    lines = lines[:-2]
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and len(rule := lines[-1].strip()) >= 8 and set(rule.replace("─", "-")) <= {"-"}:
        lines.pop()
    return "\n".join(lines).rstrip()


@dataclass(slots=True)
class Engine:
    """One console's commands and history; `run` is how a command's words reach `hermes`."""

    run: Callable[[list[str]], tuple[int, str]]
    context: Context[object] | None = None          # for the commands done here (`Command.own`)
    history: list[str] = field(default_factory=list)
    commands: dict[tuple[str, ...], Command] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for command in (*BUILTINS, *_family_commands(), SEND):
            self.commands.setdefault(command.path, command)

    def execute(self, line: str, *, confirmed: bool = False) -> Result:
        raw = line.strip()
        if not raw:
            return Result(Status.OK)
        try:
            try:
                tokens = split_line(raw)
            except ValueError as error:
                raise Refused(f"Could not parse command: {error}") from None
            if tokens[:1] == ["hermes"]:
                tokens = tokens[1:]
            if not tokens:
                return Result(Status.OK, self.help_text())
            if "$(" in raw or "`" in raw or any(t in _SHELL_TOKENS for t in tokens) or any(c in raw for c in "|<>;"):
                raise Refused("Hermes Console does not run shell syntax. Use one supported Hermes command at a time.")
            if (own := self._own(tokens)) is not None:
                if raw not in ("history", "clear"):
                    self.history.append(raw)
                return own
            command, args = self._resolve(tokens)
            if command.question and not confirmed:
                return Result(Status.CONFIRM, line=raw, question=command.question)
            argv = command.argv(args)
            if confirmed and command.answered:
                argv = _answers(command.path, argv)
            if command.own is not None and self.context is not None:
                try:
                    text = command.own(self.context, args)
                except _Delegate as delegated:
                    argv = delegated.argv
                else:
                    self.history.append(raw)
                    return Result(Status.OK, _capped(text.rstrip()), raw)
            code, text = self.run(argv)
            if code:
                raise Refused(text.strip() or f"Command exited with status {code}")
            text = _footerless(text) if command.strip_footer else text.rstrip()
            self.history.append(raw)
            return Result(Status.OK, _capped(text), raw)
        except Refused as error:
            return Result(Status.ERROR, str(error).strip(), raw)

    def help_text(self, subject: str | None = None) -> str:
        if subject:
            command, _args = self._resolve(subject.split())
            return f"{command.usage}\n{command.summary}"
        lines = ["Hermes Console", "", "Supported commands:"]
        for command in sorted(self.commands.values(), key=lambda c: c.usage):
            summary = " ".join(command.summary.split())
            summary = summary if len(summary) <= 76 else f"{summary[:73].rstrip()}..."
            lines.append(f"{' *' if command.question else '  '} {command.usage:<32} {summary}")
        lines += ["", "* requires confirmation", "Built-ins: help, help <command>, history, clear, exit, quit"]
        return "\n".join(lines)

    def _own(self, tokens: list[str]) -> Result | None:
        head = tokens[0]
        if head == "help":
            try:
                return Result(Status.OK, self.help_text(" ".join(tokens[1:]).strip() or None))
            except Refused as error:
                return Result(Status.ERROR, str(error))
        if head == "history":
            return Result(Status.OK, "\n".join(f"{i}: {line}" for i, line in enumerate(self.history, 1))
                          or "No history yet.")
        if head == "clear":
            return Result(Status.CLEAR, "\033[2J\033[H")
        return Result(Status.EXIT) if head in ("exit", "quit") else None

    def _resolve(self, tokens: Sequence[str]) -> tuple[Command, list[str]]:
        first = tokens[0]
        if first.startswith("-"):
            raise Refused(f"{first} is not available in Hermes Console.")
        if first in BLOCKED_TOP:
            raise Refused(f"`hermes {first}` is not available in Hermes Console.")
        if why := BLOCKED_PAIRS.get((first, tokens[1]) if len(tokens) > 1 else ("", "")):
            raise Refused(why)
        for size in range(min(len(tokens), 3), 0, -1):
            if command := self.commands.get(tuple(tokens[:size])):
                return command, list(tokens[size:])
        probe = " ".join(tokens[:2]) if len(tokens) > 1 else first
        near = difflib.get_close_matches(probe, [" ".join(p) for p in self.commands], n=3, cutoff=0.45)
        hint = f" Did you mean: {', '.join(near)}?" if near else ""
        raise Refused(f"Unsupported Hermes Console command: {probe}.{hint}")


def _capped(text: str) -> str:
    if len(text) <= OUTPUT_LIMIT:
        return text
    return f"{text[:OUTPUT_LIMIT]}\n... output truncated ({len(text) - OUTPUT_LIMIT} bytes omitted)"


def runner(home: Home, environ: Mapping[str, str]) -> Callable[[list[str]], tuple[int, str]]:
    """`hermes <argv>` for *home*'s profile with no input: (exit status, what it printed: stdout then stderr)."""
    pin = ["-p", "default"] if home.profile.is_default else []
    env = {**environ, "HERMES_HOME": str(home.path)}

    def run(argv: list[str]) -> tuple[int, str]:
        done = subprocess.run([sys.executable, "-I", "-m", "hermes.cli", *pin, *argv], env=env, check=False,
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace")
        return done.returncode, done.stdout + done.stderr
    return run


def repl(engine: Engine, stdin: IO[str], stdout: IO[str], stderr: IO[str], *, interactive: bool) -> int:
    def say(text: str, end: str = "\n") -> None:
        if interactive:
            print(text, end=end, file=stdout, flush=True)

    say("Hermes Console. Type `help` for commands, `exit` to quit.")
    while True:
        say("hermes> ", end="")
        line = stdin.readline()
        if line == "":
            say("")
            return 0
        result = engine.execute(line)
        if result.status is Status.CONFIRM:
            if not interactive:
                print(f"Confirmation required: {result.question}", file=stderr)
                return 1
            print(f"{result.question} [y/N] ", end="", file=stdout, flush=True)
            if stdin.readline().strip().lower() not in ("y", "yes"):
                print("Cancelled.", file=stdout)
                continue
            result = engine.execute(result.line, confirmed=True)
        if result.output:
            print(result.output, file=stderr if result.status is Status.ERROR else stdout, flush=True)
        if result.status is Status.EXIT:
            return 0


def main(ctx: Context[object]) -> int:
    return repl(Engine(runner(ctx.home, ctx.environ), ctx), sys.stdin, sys.stdout, sys.stderr,
                interactive=sys.stdin.isatty())


