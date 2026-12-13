"""Bare `hermes` on a terminal (and `--tui`, `--native`, accepted as the same): the launcher of the
terminal UI in `apps/tui`.

It settles before the UI starts what only it can say (the flags it refuses, the session
`--resume`/`--continue` name, with main's errors), then runs `node <bundle>` with stdio inherited
and the environment the UI reads (`HERMES_HOME`, `HERMES_PYTHON`, `HERMES_CWD`, `HERMES_TUI_RESUME`,
`HERMES_TUI_SESSION`, `HERMES_TUI_ACTIVE_SESSION_FILE`) plus the installed runtime's `PATH`, so the
backend the UI starts finds the same python3/node/rg a REPL session does. The flags that shape a new
conversation (`-m`, `--provider`, `--reasoning`, `-t`, `-s`, `--yolo`, ...) reach the UI as one JSON
value in `HERMES_TUI_SESSION`, the wire's `NewSession`, which the UI sends with the conversation's
first request. After the UI exits (0 or 130) it prints the resume epilogue for the session the UI
last showed. Every millisecond spent here before the spawn is added to the time to the UI's first
frame, so the plain launch imports no session store, no config parser and no subprocess machinery.
"""

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt
from hermes.cli.gateway_demand import ensure_behind

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from hermes.cli.context import Context
    from hermes.core.home import Home

BUNDLE = Path("dist") / "hermes-tui.js"
TERMINAL_BUNDLE = Path("dist") / "hermes-terminal.js"
_TRUE = ("1", "true", "yes", "on")
# Refused before anything starts (exit 2, main's refusal): the UI's session cannot take them, and
# dropping them would run it on the profile's own endpoint or credentials, past the turn or time
# limit asked for, in the checkout instead of a worktree, or without the profile asked for
# (contracts/intended/REASONS.md "the terminal UI's launch flags").
_UNFORWARDED = {"api_key": "--api-key", "base_url": "--base-url", "max_turns": "--max-turns",
                "run_budget": "--run-budget", "worktree": "--worktree", "cpu_profile": "--cpu-profile"}
# What these refused flags have in config.yaml instead, for the refusal's second line.
_CONFIGURED = {"api_key": "model.api_key", "base_url": "model.base_url", "max_turns": "agent.max_turns",
               "run_budget": "agent.run_budget_seconds"}
# One query answered and gone: these launches are the one-shot path, never the UI.
_ONE_SHOT = ("query", "query_file", "image", "oneshot_exit")
# Internal hand-offs to the UI: a value inherited from an outer launch must never leak into this one.
_HANDOFFS = ("HERMES_TUI_RESUME", "HERMES_TUI_SESSION", "HERMES_TUI_OWNER_PID", "HERMES_TUI_RESUME_ARGV",
             "HERMES_TUI_RESUME_SESSION_ONLY")


def wanted(ctx: Context) -> bool:
    """Whether this chat launch is the terminal UI. Bare `hermes` on a terminal is (plans/terminal.md: one
    terminal UI); `--tui` and `--native` are accepted and mean the same. Not the UI: `--format
    stream-json`, `--cli`, a one-shot query (`-q`, `--query-file`, `--image`, `--oneshot`) and a launch
    without a terminal."""
    args = ctx.args
    if getattr(args, "output_format", "text") == "stream-json" or getattr(args, "cli", False):
        return False
    if any(getattr(args, dest, None) for dest in _ONE_SHOT):
        return False
    if getattr(args, "tui", False) or getattr(args, "tui_native", False):
        return True
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
    except (AttributeError, ValueError, OSError):
        return False
    return ctx.environ.get("HERMES_TERMINAL") != "0"


def main(ctx: Context) -> int:
    args = ctx.args
    refused = [dest for dest in _UNFORWARDED if getattr(args, dest, None)]
    if refused:
        configured = " / ".join(_CONFIGURED[dest] for dest in refused if dest in _CONFIGURED)
        sys.stderr.write(f"Error: Unsupported --tui options: {', '.join(_UNFORWARDED[d] for d in refused)}. "
                         "No session was started.\n"
                         + (f"  Set {configured} in config.yaml instead.\n" if configured else ""))
        return 2
    if getattr(args, "create_if_missing", False) and isinstance(getattr(args, "continue_last", None), str):
        raise NotBuilt("hermes --tui --continue NAME --create-if-missing")
    tui_dir = ctx.environ.get("HERMES_TUI_DIR")
    if getattr(args, "tui_dev", False) and tui_dir:
        sys.stderr.write(f"Error: --dev is incompatible with HERMES_TUI_DIR={tui_dir}\n"
                         "The prebuilt TUI has no source code to hot-reload.\n"
                         "Unset HERMES_TUI_DIR (e.g. `unset HERMES_TUI_DIR`) to use --dev from a checkout.\n")
        return 1
    if (in_dir := getattr(args, "in_dir", None)) and not _enter(in_dir):
        return 1
    go, session = _session(ctx)
    if not go:
        return 1
    create = new_session(args, ctx.environ)
    if _bypass(ctx.environ, args) and session is None and not (getattr(args, "model", None)
                                                               or ctx.environ.get("HERMES_MODEL", "").strip()):
        sys.stderr.write("Error: --safe-mode / --ignore-user-config (or HERMES_IGNORE_USER_CONFIG=1) read no "
                         "profile default model: pass --model explicitly.\n  Example: hermes --tui --safe-mode "
                         "--provider openrouter --model anthropic/claude-sonnet-4\n")
        return 1
    ensure_behind(ctx.home, ctx.environ)  # main ensures its gateway on every chat surface (plans/cli.md item 3)
    return _launch(ctx, session, create, dev=bool(getattr(args, "tui_dev", False)))


def new_session(args: Any, environ: Mapping[str, str]) -> dict[str, object]:
    """The flags that shape a new conversation as the wire's `NewSession` (`hermes.rpc.methods`), only
    the ones given: `--model`/`--provider` (the wire's `ModelChoice` holds both; an empty one is "not
    given", as the agent reads it), `--reasoning`, `-t` and `-s` split on commas, the switches, and
    `--source`. `--safe-mode` and `HERMES_IGNORE_USER_CONFIG=1` fold into `ignore_user_config` (and
    `--safe-mode` into `ignore_rules`), as every chat launch folds them."""
    safe = bool(getattr(args, "safe_mode", False))
    create: dict[str, object] = {}
    model, provider = getattr(args, "model", None), getattr(args, "provider", None)
    if model or provider:
        create["model"] = {"provider": provider or "", "model": model or ""}
    if reasoning := getattr(args, "reasoning", None):
        create["reasoning"] = reasoning
    if (toolsets := _split(getattr(args, "toolsets", None))) is not None:
        create["toolsets"] = list(toolsets)
    if skills := [name for value in getattr(args, "skills", None) or () for name in _split(value) or ()]:
        create["skills"] = skills
    switches = {"yolo": bool(getattr(args, "yolo", False)), "checkpoints": bool(getattr(args, "checkpoints", False)),
                "pass_session_id": bool(getattr(args, "pass_session_id", False)),
                "accept_hooks": bool(getattr(args, "accept_hooks", False)),
                "ignore_rules": safe or bool(getattr(args, "ignore_rules", False)),
                "ignore_user_config": safe or bool(getattr(args, "ignore_user_config", False))
                or environ.get("HERMES_IGNORE_USER_CONFIG") == "1"}
    create.update((name, True) for name, on in switches.items() if on)
    if source := getattr(args, "source", None):
        create["source"] = source
    return create


def _split(value: str | None) -> tuple[str, ...] | None:
    return None if value is None else tuple(part.strip() for part in value.split(",") if part.strip())


def _bypass(environ: Mapping[str, str], args: Any) -> bool:
    if getattr(args, "safe_mode", False) or getattr(args, "ignore_user_config", False):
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


def _session(ctx: Context) -> tuple[bool, str | None]:
    """Whether to start, and the session id to open (None: a new one); main's line says why not."""
    args = ctx.args
    resume = getattr(args, "resume", None)
    named = getattr(args, "continue_last", None)
    if not resume and not named:
        return True, None
    if resume is None and named is True and getattr(args, "create_if_missing", False):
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
    if not (getattr(args, "no_restore_cwd", False) or getattr(args, "in_dir", None)):
        sessions.restore_cwd(ctx.home.path, found)
    return True, found


def _launch(ctx: Context, session: str | None, create: dict[str, object], *, dev: bool) -> int:
    import tempfile

    env = _environment(ctx, session, create)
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


def _environment(ctx: Context, session: str | None, create: dict[str, object]) -> dict[str, str]:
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
    if create:
        env["HERMES_TUI_SESSION"] = json.dumps(create)
    if getattr(ctx.args, "safe_mode", False):
        env["HERMES_SAFE_MODE"] = "1"  # the backend's MCP servers stay off (`hermes.tools.mcp.config`)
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
    terminal = environ.get("HERMES_TERMINAL") != "0"  # the old `hermes-tui.js` only on request, until it goes
    custom = environ.get("HERMES_TUI_DIR")
    name = TERMINAL_BUNDLE if terminal else BUNDLE
    candidates = ([Path(custom) / name] if custom else []) + [checkout / name]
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
    # OpenTUI's native core is reached through Node's FFI (Node >= 26.4; pm ships 26.12).
    return [node, "--experimental-ffi", "--no-warnings", str(bundle)] if terminal else [node, str(bundle)]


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
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    value = data.get("session_id") if isinstance(data, dict) else None
    return str(value).strip() or None if value else None
