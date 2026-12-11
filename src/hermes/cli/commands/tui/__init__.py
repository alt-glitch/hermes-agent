"""`hermes --tui` (also `--native`, `HERMES_TUI=1` and `display.interface: tui` on a terminal): the
launcher of the terminal UI in `apps/tui`.

It settles before the UI starts what only it can say (the flags the UI cannot carry, the session
`--resume`/`--continue` name, with main's errors), then runs `node <bundle>` with stdio inherited
and the environment the UI reads (`HERMES_HOME`, `HERMES_PYTHON`, `HERMES_CWD`, `HERMES_TUI_RESUME`,
`HERMES_TUI_ACTIVE_SESSION_FILE`) plus the installed runtime's `PATH`, so the backend the UI starts
finds the same python3/node/rg a REPL session does. After the UI exits (0 or 130) it prints the
resume epilogue for the session the UI last showed. Every millisecond spent here before the spawn
is added to the time to the UI's first frame, so the plain launch imports no session store, no
config parser and no subprocess machinery.
"""

import contextlib
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt
from hermes.cli.table import Root
from hermes.cli.table.chat import Chat

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from hermes.cli.context import Context
    from hermes.core.home import Home

BUNDLE = Path("dist") / "hermes-tui.js"
_TRUE = ("1", "true", "yes", "on")
# Internal hand-offs to the UI: a value inherited from an outer launch must never leak into this one.
_HANDOFFS = ("HERMES_TUI_RESUME", "HERMES_TUI_OWNER_PID", "HERMES_TUI_RESUME_ARGV", "HERMES_TUI_RESUME_SESSION_ONLY")


def wanted(ctx: Context[Root] | Context[Chat]) -> bool:
    """Whether this chat launch is the terminal UI, in main's order: `--format stream-json` and an
    ignored config without an explicit `--tui` stay classic; `--cli` wins; `--tui`/`--native` choose
    it; without a terminal never; then `HERMES_TUI=1`, then `display.interface: tui`."""
    args = ctx.args
    explicit = bool(args.tui)
    if isinstance(args, Chat) and args.output_format == "stream-json":
        return False
    if not explicit and (args.safe_mode or args.ignore_user_config):
        return False
    if args.cli:
        return False
    if explicit or args.tui_native:
        return True
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
    except (AttributeError, ValueError, OSError):
        return False
    if ctx.environ.get("HERMES_TUI") == "1":
        return True
    return not ctx.ignores_user_config and _interface(ctx.home.path, ctx.environ) == "tui"


def _interface(home: Path, environ: Mapping[str, str]) -> str:
    """`display.interface`. Most config files never name it, so the text is looked at before the
    file is parsed: a bare `hermes` pays for the parse only when the key is there."""
    try:
        text = (home / "config.yaml").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return "cli"
    if "interface" not in text:
        return "cli"
    value = _config(home, environ).get("display", {})
    value = value.get("interface", "cli") if isinstance(value, dict) else "cli"
    return value.strip().lower() if isinstance(value, str) else "cli"


def _config(home: Path, environ: Mapping[str, str]) -> Mapping[str, Any]:
    from hermes.core.config.layers import effective
    from hermes.core.config.store import ConfigStore, Unreadable

    try:
        return ConfigStore(home).load(lookup=environ.get).data
    except (Unreadable, OSError, ValueError):
        return effective({}, lookup=environ.get)


def _unforwarded(args: Root | Chat) -> list[str]:
    """Refused by main before anything starts (exit 2): dropping them would run the session on the
    profile's own endpoint, credentials or effort."""
    given = ((args.api_key, "--api-key"), (args.base_url, "--base-url")) if isinstance(args, Chat) else ()
    return [flag for value, flag in (*given, (args.reasoning, "--reasoning")) if value]


def _not_carried(args: Root | Chat, root: Root) -> str | None:
    """The first flag main hands to the UI's session that this UI and its backend do not take yet."""
    chat = ((args.query, "-q"), (args.query_file, "--query-file"), (args.image, "--image")) if isinstance(
        args, Chat) else ()
    common = ((args.model, "--model"), (args.provider, "--provider"), (args.toolsets, "--toolsets"),
              (args.skills, "--skills"), (args.tui_native, "--native"), (args.worktree, "--worktree"),
              (args.checkpoints, "--checkpoints"), (args.pass_session_id, "--pass-session-id"))
    later = ((args.max_turns, "--max-turns"), (args.accept_hooks, "--accept-hooks"), (args.yolo, "--yolo"),
             (args.verbose, "--verbose"), (args.quiet, "--quiet"), (args.source, "--source"),
             (args.ignore_rules, "--ignore-rules"), (root.cpu_profile, "--cpu-profile"),
             (args.run_budget, "--run-budget"),
             (args.oneshot_exit, "--oneshot")) if isinstance(args, Chat) else (
        (args.accept_hooks, "--accept-hooks"), (args.yolo, "--yolo"), (args.ignore_rules, "--ignore-rules"),
        (args.cpu_profile, "--cpu-profile"))
    return next((flag for value, flag in (*chat, *common, *later) if value), None)


def main(ctx: Context[Root] | Context[Chat]) -> int:
    args = ctx.args
    refused = _unforwarded(args)
    if refused:
        sys.stderr.write(f"Error: Unsupported --tui options: {', '.join(refused)}. No session was started.\n"
                         f"  Use classic chat for this launch: hermes chat --cli {' '.join(refused)} ...\n"
                         "  Or set model.base_url / agent.reasoning_effort in config.yaml (/reasoning in the TUI).\n")
        return 2
    unbuilt = _not_carried(args, ctx.root)
    if unbuilt:
        raise NotBuilt(f"hermes --tui {unbuilt}")
    if isinstance(args, Chat) and args.create_if_missing and isinstance(args.continue_last, str):
        raise NotBuilt("hermes --tui --continue NAME --create-if-missing")
    tui_dir = ctx.environ.get("HERMES_TUI_DIR")
    if args.tui_dev and tui_dir:
        sys.stderr.write(f"Error: --dev is incompatible with HERMES_TUI_DIR={tui_dir}\n"
                         "The prebuilt TUI has no source code to hot-reload.\n"
                         "Unset HERMES_TUI_DIR (e.g. `unset HERMES_TUI_DIR`) to use --dev from a checkout.\n")
        return 1
    if (in_dir := args.in_dir) and not _enter(in_dir):
        return 1
    go, session = _session(ctx)
    if not go:
        return 1
    if _bypass(ctx.environ, args):
        if session is None and not ctx.environ.get("HERMES_MODEL", "").strip():
            sys.stderr.write("Error: --safe-mode / --ignore-user-config (or HERMES_IGNORE_USER_CONFIG=1) read no "
                             "profile default model: pass --model explicitly.\n  Example: hermes --tui --safe-mode "
                             "--provider openrouter --model anthropic/claude-sonnet-4\n")
            return 1
        raise NotBuilt("hermes --tui --safe-mode")
    return _launch(ctx, session, dev=bool(args.tui_dev))


def _bypass(environ: Mapping[str, str], args: Root | Chat) -> bool:
    if args.safe_mode or args.ignore_user_config:
        return True
    return any(environ.get(name, "").strip().lower() in _TRUE
               for name in ("HERMES_SAFE_MODE", "HERMES_IGNORE_USER_CONFIG"))


def _enter(in_dir: str) -> bool:
    """`--in DIR`: the launch starts there, and `latest`/`-c` look for DIR's sessions."""
    target = os.path.abspath(os.path.expanduser(in_dir))
    if not os.path.isdir(target):
        print(f"Error: --in directory not found: {in_dir}")
        return False
    try:
        os.chdir(target)
    except OSError as error:
        print(f"Error: cannot enter --in directory {in_dir}: {error}")
        return False
    return True


def _session(ctx: Context[Root] | Context[Chat]) -> tuple[bool, str | None]:
    """Whether to start, and the session id to open (None: a new one); main's line says why not."""
    args = ctx.args
    resume = args.resume
    named = args.continue_last
    if not resume and not named:
        return True, None
    if resume is None and named is True and isinstance(args, Chat) and args.create_if_missing:
        sys.stderr.write("--create-if-missing requires a session name: `-c <name> --create-if-missing`\n")
    from hermes.cli.commands.tui import sessions as sessions

    latest = resume is not None and resume.strip().lower() == "latest"
    if latest or (resume is None and named is True):
        found = sessions.latest(ctx.home.path, Path.cwd())
        if found is None and latest:
            print("No previous TUI session found to resume.\nUse 'hermes sessions list' to see available sessions.")
        elif found is None:
            sys.stderr.write("No previous TUI session to continue. Start a new one with `hermes`, or list sessions "
                             "with `hermes sessions list`.\n")
    else:
        asked = resume if resume is not None else str(named)
        found = sessions.named(ctx.home.path, asked)
        if found is None and resume is None:
            sys.stderr.write(f"No session found matching '{asked}'.\nUse 'hermes sessions list' to see available "
                             "sessions, or pass --create-if-missing to start a new session with that title.\n")
        elif found is None:
            return True, asked  # main opens it anyway; the UI says it is not found
    if found is None:
        return False, None
    if not (args.no_restore_cwd or args.in_dir):
        sessions.restore_cwd(ctx.home.path, found)
    return True, found


def _launch(ctx: Context[object], session: str | None, *, dev: bool) -> int:
    import tempfile

    env = _environment(ctx, session)
    command = _command(ctx.environ, env, dev=dev)
    if command is None:
        return 1
    fd, active = tempfile.mkstemp(prefix="hermes-tui-active-session-", suffix=".json")
    os.close(fd)
    env["HERMES_TUI_ACTIVE_SESSION_FILE"] = active
    try:
        code = _run(command, env)
        if code in (0, 130):
            from hermes.cli.commands.tui import sessions as sessions

            sessions.epilogue(ctx.home, ctx.environ, _shown(active) or session)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(active)
    return code


def _environment(ctx: Context[object], session: str | None) -> dict[str, str]:
    env = {key: value for key, value in ctx.environ.items() if key not in _HANDOFFS}
    env["HERMES_HOME"] = str(ctx.home.path)
    env = _runtime_env(ctx.home, env)
    cwd = os.getcwd()
    env["HERMES_CWD"] = cwd
    env["HERMES_PYTHON"] = sys.executable
    if (env.get("TERMINAL_ENV") or "local") == "local":
        env["TERMINAL_CWD"] = cwd
    if session:
        env["HERMES_TUI_RESUME"] = session
    return env


def _runtime_env(home: Home, env: dict[str, str]) -> dict[str, str]:
    """*env* with the PATH entries of the tools this install provisioned put first (pm's view of
    the install; unchanged where the home has no install)."""
    try:
        from pm import Layout, tool_env
    except ImportError:
        return env
    try:
        return tool_env(Layout.resolve(environ=env), base=env)
    except (OSError, ValueError):
        return env


def _command(environ: Mapping[str, str], env: dict[str, str], *, dev: bool) -> list[str] | None:
    """`node <bundle>` (or the UI's sources under `--dev`), or None after saying what is missing."""
    import shutil

    checkout = Path(__file__).resolve().parents[5] / "apps" / "tui"
    if dev:
        bun = shutil.which("bun", path=env.get("PATH"))
        if bun is None:
            print("Error: --dev runs the TUI's TypeScript sources with Bun, and `bun` was not found on PATH.")
            return None
        env["NODE_ENV"] = env.get("NODE_ENV") or "development"
        return [bun, "--no-install", str(checkout / "src" / "entry.ts")]
    custom = environ.get("HERMES_TUI_DIR")
    candidates = ([Path(custom) / BUNDLE] if custom else []) + [checkout / BUNDLE]
    bundle = next((path for path in candidates if path.is_file()), None)
    if bundle is None:
        raise NotBuilt("hermes --tui (building the TUI from source)")
    node = _node(environ, env)
    if node is None:
        print("Node.js is required for the TUI but `node` was not found. Install it from https://nodejs.org (run "
              "`hermes doctor` for the install hint for your OS), then retry `hermes --tui`. To keep working now, "
              "run `hermes --cli`.")
        return None
    env["NODE_ENV"] = env.get("NODE_ENV") or "production"
    return [node, str(bundle)]


def _node(environ: Mapping[str, str], env: Mapping[str, str]) -> str | None:
    """`HERMES_NODE` when it is an executable file, else the node this install provisioned, else
    the first `node` on the runtime PATH."""
    explicit = environ.get("HERMES_NODE")
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    try:
        from pm import Layout, find_tool

        tool = find_tool(Layout.resolve(environ=env), "node")
        if tool is not None:
            return str(tool.executable)
    except (ImportError, OSError, ValueError):
        pass
    import shutil

    return shutil.which("node", path=env.get("PATH"))


def _run(command: list[str], env: dict[str, str]) -> int:
    """Run the UI in this terminal until it exits; its exit code (128+N when a signal ended it).
    Ctrl+C reaches the UI as a key, and a SIGINT or a hangup sent to the whole foreground group
    reaches the UI too: the launcher outlives it to print the epilogue and remove its file."""
    import signal

    caught = [s for s in (signal.SIGINT, getattr(signal, "SIGHUP", None)) if s is not None]
    previous = {sig: signal.signal(sig, _ignore) for sig in caught}
    try:
        if hasattr(os, "posix_spawn"):
            pid = os.posix_spawn(command[0], command, env)
            status = os.waitpid(pid, 0)[1]
            return os.waitstatus_to_exitcode(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status)
        import subprocess

        return subprocess.call(command, env=env)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _ignore(_signum: int, _frame: object) -> None:
    """A handler, not SIG_IGN: an ignored disposition would be inherited by the UI across exec."""


def _shown(path: str) -> str | None:
    """The session the UI last showed (`{"session_id": ...}`, written by the UI), or None."""
    import json

    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    value = data.get("session_id") if isinstance(data, dict) else None
    return str(value).strip() or None if value else None
