"""Bare `hermes` on a terminal (also `--tui` and `--native`): the launcher of the
terminal UI in `apps/tui`.

It settles before the UI starts what only it can say (the flags the UI cannot carry, the session
`--resume`/`--continue` name, with main's errors), then runs `node <bundle>` with stdio inherited
and the environment the UI reads (`HERMES_HOME`, `HERMES_PYTHON`, `HERMES_CWD`, `HERMES_TUI_RESUME`,
`HERMES_TUI_ACTIVE_SESSION_FILE`) plus the installed runtime's `PATH`, so the backend the UI starts
finds the same python3/node/rg a REPL session does. After the UI exits (0 or 130) it prints the
resume epilogue for the session the UI last showed; when it exits 42 (`/update`) it becomes `hermes update`.
Every millisecond spent here before the spawn
is added to the time to the UI's first frame, so the plain launch imports no session store, no
config parser for an empty home and no subprocess machinery.
"""

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt
from hermes.cli.gateway_demand import ensure_behind
from hermes.cli.repl import directory
from hermes.cli.repl.launch import QueryError, attachments, options, read_query

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from hermes.cli.context import Context
    from hermes.core.home import Home

BUNDLE = Path("dist") / "hermes-terminal.js"
_TRUE = ("1", "true", "yes", "on")
UPDATE = 42  # the UI's `/update`: it exits with this and the launcher becomes `hermes update` (main's code)
# Internal hand-offs to the UI: a value inherited from an outer launch must never leak into this one.
_HANDOFFS = ("HERMES_TUI_PROVIDER", "HERMES_TUI_RESUME_CWD", "HERMES_TUI_RESUME",
             "HERMES_TUI_OWNER_PID", "HERMES_TUI_RESUME_ARGV", "HERMES_TUI_RESUME_SESSION_ONLY",
             "HERMES_TUI_TOOLSETS", "HERMES_TUI_SKILLS", "HERMES_TUI_MAX_TURNS", "HERMES_TUI_CHECKPOINTS",
             "HERMES_TUI_PASS_SESSION_ID", "HERMES_TUI_IGNORE_RULES", "HERMES_TUI_ACCEPT_HOOKS", "HERMES_TUI_YOLO",
             "HERMES_TUI_QUERY", "HERMES_TUI_IMAGES", "HERMES_TUI_TOOL_PROGRESS", "HERMES_TUI_REASONING",
             "HERMES_TUI_BASE_URL", "HERMES_TUI_API_KEY", "HERMES_TUI_SOURCE", "HERMES_TUI_IGNORE_USER_CONFIG")


def interactive(ctx: Context) -> bool:
    """Whether this chat launch is a conversation a person holds (the terminal UI, or its line fallback
    without a terminal), rather than one query answered and exited. As `main` decides: `--format
    stream-json` answers one query; `-q`/`--query-file` answers and exits with `-Q`, `--oneshot` or no
    terminal, and on a terminal seeds the conversation with its text. `--cli`, `--tui` and `--native`
    all open the one terminal UI (`--cli` was `main`'s classic prompt: an old alias keeps working)."""
    args = ctx.args
    if getattr(args, "output_format", "text") == "stream-json":
        return False
    if not (getattr(args, "query", None) or getattr(args, "query_file", None)):
        return True
    return not (getattr(args, "quiet", False) or getattr(args, "oneshot_exit", False) or not _terminal())


def _terminal() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def _config(home: Path, environ: Mapping[str, str]) -> Mapping[str, Any]:
    from hermes.core.config.layers import effective
    from hermes.core.config.store import ConfigStore, Unreadable

    try:
        return ConfigStore(home).load(lookup=environ.get).data
    except (Unreadable, OSError, ValueError):
        return effective({}, lookup=environ.get)


def main(ctx: Context) -> int:
    args = ctx.args
    if getattr(args, "run_budget", None) is not None:
        raise NotBuilt("hermes --run-budget")  # the agent has no wall-clock budget yet (agent.run_budget_seconds)
    tui_dir = ctx.environ.get("HERMES_TUI_DIR")
    if getattr(args, "tui_dev", False) and tui_dir:
        sys.stderr.write(f"Error: --dev is incompatible with HERMES_TUI_DIR={tui_dir}\n"
                         "The prebuilt TUI has no source code to hot-reload.\n"
                         "Unset HERMES_TUI_DIR (e.g. `unset HERMES_TUI_DIR`) to use --dev from a checkout.\n")
        return 1
    try:
        seed = _seed(ctx)
    except QueryError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    if (in_dir := getattr(args, "in_dir", None)) and not directory.enter(in_dir):
        return 1
    go, session = _session(ctx)
    if not go:
        return 1
    if _bypass(ctx.environ, args) and session is None and not getattr(args, "model", None) \
            and not ctx.environ.get("HERMES_MODEL", "").strip():
        sys.stderr.write("Error: --safe-mode / --ignore-user-config (or HERMES_IGNORE_USER_CONFIG=1) read no "
                         "profile default model: pass --model explicitly.\n  Example: hermes --tui --safe-mode "
                         "--provider openrouter --model anthropic/claude-sonnet-4\n")
        return 1
    if getattr(args, "worktree", False):
        try:
            ctx = directory.isolate(ctx)
        except (OSError, ValueError) as error:
            print(f"Failed to create the session worktree: {error}", file=sys.stderr)
            return 1
    from hermes.cli.commands import hooks
    from hermes.cli.repl import consent

    if not hooks.prompt(ctx):
        return 1
    # main asks before `hermes --tui` too, not when -q seeds the chat or the config cannot be saved
    consent.offer_before_chat(ctx.home, ctx.environ, query=seed.get("HERMES_TUI_QUERY"),
                              ignore_user_config=_bypass(ctx.environ, args))
    ensure_behind(ctx.home, ctx.environ)  # main ensures its gateway on every chat surface (plans/cli.md item 3)
    code = _launch(ctx, session, seed, dev=bool(getattr(args, "tui_dev", False)))
    if code == UPDATE:
        _update()
    return code


def _update() -> None:
    """Become `hermes update` of this install, the chat's flags left behind (main's main_tui_launch: relaunch
    `["update"]` with preserve_inherited=False). Returns only when no `hermes` could be started."""
    print("\n☤ Launching update...\n", flush=True)
    hermes = _hermes_bin()
    try:
        os.execvp(hermes, [hermes, "update"])
    except OSError as error:
        print(f"Could not start `{hermes} update`: {error}. Run `hermes update` yourself.", file=sys.stderr)


def _seed(ctx: Context) -> dict[str, str]:
    """What the conversation starts with, as the UI's hand-off: the `-q`/`--query-file` text sent as the
    first message (literally: never a slash command), the `--image` (and a pasted image path leading the
    query) attached to it. `main`'s classic prompt and its TUI both seed a terminal session this way."""
    query, images = attachments(read_query(ctx.args), getattr(ctx.args, "image", None), ctx.environ)
    env: dict[str, str] = {}
    if query:
        env["HERMES_TUI_QUERY"] = query
    if images:
        env["HERMES_TUI_IMAGES"] = json.dumps([str(path) for path in images])
    return env


def _bypass(environ: Mapping[str, str], args: Any) -> bool:
    if getattr(args, "safe_mode", False) or getattr(args, "ignore_user_config", False):
        return True
    return any(environ.get(name, "").strip().lower() in _TRUE
               for name in ("HERMES_SAFE_MODE", "HERMES_IGNORE_USER_CONFIG"))


def _session(ctx: Context) -> tuple[bool, str | None]:
    """Whether to start, and the session id to open (None: a new one); main's line says why not."""
    args = ctx.args
    resume = getattr(args, "resume", None)
    named = getattr(args, "continue_last", None)
    if not resume and not named:
        return True, None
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
        if found is None and resume is None and getattr(args, "create_if_missing", False):
            from hermes.cli.repl.named import claim, failure

            if created := claim(ctx.home.path, asked, "tui"):
                return True, created
            print(failure(asked), file=sys.stderr)
            return False, None
        if found is None and resume is None:
            sys.stderr.write(f"No session found matching '{asked}'.\nUse 'hermes sessions list' to see available "
                             "sessions, or pass --create-if-missing to start a new session with that title.\n")
        elif found is None:
            return True, asked  # main opens it anyway; the UI says it is not found
    if found is None:
        return False, None
    if not directory.pinned(args):
        sessions.restore_cwd(ctx.home.path, found)
    return True, found


def _launch(ctx: Context, session: str | None, seed: Mapping[str, str], *, dev: bool) -> int:
    import tempfile

    env = _environment(ctx, session)
    env.update(seed)
    command = _command(ctx.environ, env, dev=dev)
    if command is None:
        return 1
    fd, active = tempfile.mkstemp(prefix="hermes-tui-active-session-", suffix=".json")
    os.close(fd)
    env["HERMES_TUI_ACTIVE_SESSION_FILE"] = active
    try:
        code = _run(command, env)
        if code in (0, 130) and _terminal():  # off a terminal (the line fallback) stdout is the replies alone
            from hermes.cli.commands.tui import sessions as sessions

            sessions.epilogue(ctx.home, ctx.environ, _shown(active) or session)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(active)
    return code


def _environment(ctx: Context, session: str | None) -> dict[str, str]:
    env = {key: value for key, value in ctx.environ.items() if key not in _HANDOFFS}
    env["HERMES_HOME"] = str(ctx.home.path)
    env = _runtime_env(ctx.home, env)
    cwd = os.getcwd()
    env["HERMES_CWD"] = cwd
    env["HERMES_PYTHON"] = sys.executable
    env.setdefault("HERMES_BIN", _hermes_bin())
    env["HERMES_TUI_NATIVE"] = "1" if _native(ctx) else "0"
    if (env.get("TERMINAL_ENV") or "local") == "local":
        env["TERMINAL_CWD"] = cwd
    if session:
        env["HERMES_TUI_RESUME"] = session
        if directory.pinned(ctx.args):
            env["HERMES_TUI_RESUME_CWD"] = cwd
    env.update(_creation_options(ctx))
    return env


def _hermes_bin() -> str:
    """This install's `hermes`, for a command the UI runs in the terminal (`/setup`; main's TUI reads
    `HERMES_BIN` the same way): the script that is running when it is one, else `hermes` on PATH."""
    script = Path(sys.argv[0])
    return str(script.resolve()) if script.name == "hermes" and os.access(script, os.X_OK) else "hermes"


def _native(ctx: Context) -> bool:
    if getattr(ctx.args, "tui_native", False):
        return True
    if ctx.ignores_user_config or not (ctx.home.path / "config.yaml").is_file():
        return False
    from hermes.core.scalars import parse_bool

    display = _config(ctx.home.path, ctx.environ).get("display")
    return isinstance(display, dict) and parse_bool(display.get("tui_native"))


def _creation_options(ctx: Context) -> dict[str, str]:
    """Only the UI receives these. In particular, an explicit --yolo must not reach child processes."""

    selected = options(ctx.args, ctx.environ, source="tui")
    flags = {"CHECKPOINTS": selected.checkpoints, "PASS_SESSION_ID": selected.pass_session_id,
             "ACCEPT_HOOKS": selected.accept_hooks, "IGNORE_RULES": selected.ignore_rules, "YOLO": selected.yolo,
             "IGNORE_USER_CONFIG": selected.ignore_user_config}
    env = {f"HERMES_TUI_{key}": "1" for key, value in flags.items() if value}
    if getattr(ctx.args, "safe_mode", False):
        env["HERMES_SAFE_MODE"] = "1"  # main's `_apply_safe_mode`: MCP servers stay off in the backend too
    for key, value in (("REASONING", selected.reasoning), ("BASE_URL", selected.base_url),
                       ("API_KEY", selected.api_key), ("SOURCE", getattr(ctx.args, "source", None))):
        if value:
            env[f"HERMES_TUI_{key}"] = value
    # main's `--tui -v` / `-Q`: the session's tool progress (verbose / off), as `/verbose` sets it.
    if getattr(ctx.args, "verbose", False):
        env["HERMES_TUI_TOOL_PROGRESS"] = "verbose"
    elif getattr(ctx.args, "quiet", False):
        env["HERMES_TUI_TOOL_PROGRESS"] = "off"
    model = (selected.model or ctx.environ.get("HERMES_MODEL")
             or ctx.environ.get("HERMES_INFERENCE_MODEL") or "").strip()
    provider = (selected.provider or "").strip()
    if not provider and ":" in model:
        provider, model = _qualified(ctx, model)
    if model:
        env["HERMES_MODEL"] = model
    if provider:
        env["HERMES_TUI_PROVIDER"] = provider
    if selected.max_turns is not None:
        env["HERMES_TUI_MAX_TURNS"] = str(selected.max_turns)
    if selected.skills:
        env["HERMES_TUI_SKILLS"] = ",".join(selected.skills)
    if selected.toolsets is not None:
        env["HERMES_TUI_TOOLSETS"] = ",".join(selected.toolsets)
    return env


def _qualified(ctx: Context, raw: str) -> tuple[str, str]:
    """Split only a known provider prefix. Model versions such as qwen:7b are opaque."""
    from hermes.core.endpoint import provider_id
    from hermes.model import catalog, custom_endpoints

    prefix, _, suffix = raw.partition(":")
    if not prefix.strip() or not suffix.strip():
        return "", raw
    provider = provider_id(prefix)
    known = frozenset(catalog().providers)
    if provider not in known:
        return "", raw
    if provider == "custom" and ":" in suffix:
        config = _config(ctx.home.path, ctx.environ)
        # A configured name may itself contain colons. Prefer the longest match.
        for at in reversed([i for i, char in enumerate(suffix) if char == ":"]):
            target = f"custom:{suffix[:at].strip().lower()}"
            if suffix[at + 1:].strip() and custom_endpoints.select(config, target, known):
                return target, suffix[at + 1:].strip()
    return provider, suffix.strip()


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


def _prepared(env: dict[str, str]) -> Path | None:
    """Use the same generation as this process, including during a concurrent upgrade."""
    try:
        from pm import Layout
    except ImportError:
        return None
    layout = Layout.resolve(environ=env)
    payload = layout.payload
    if payload and Path(__file__).resolve().is_relative_to(payload / "venv"):
        if not env.get("HERMES_TUI_BACKEND"):
            # The relocatable interpreter is shared with pm. Reenter the packaged site
            # explicitly, as the package launcher does, even from an unrelated project.
            import json

            site = Path(__file__).resolve().parents[4]
            code = ("import runpy, site, sys; site.addsitedir(sys.argv.pop(1)); "
                    "runpy.run_module('hermes.rpc', run_name='__main__')")
            env["HERMES_TUI_BACKEND"] = json.dumps([sys.executable, "-I", "-S", "-B", "-c", code, str(site),
                                                      "--stdio"])
        return payload / "tui"
    generation = env.get("HERMES_GENERATION")
    if generation and (Path(generation) / "venv").resolve() == Path(sys.prefix).resolve():
        return Path(generation) / "tui"
    return None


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
        # The Solid views compile at load with @opentui/solid's Bun preload, as the bundle's build compiles them.
        preload = checkout / "node_modules" / "@opentui" / "solid" / "scripts" / "preload.js"
        return [bun, "--no-install", "--preload", str(preload), str(checkout / "src" / "main.ts")]
    custom = environ.get("HERMES_TUI_DIR")
    prepared = _prepared(env)
    candidates = ([Path(custom) / BUNDLE] if custom else []) + [(prepared or checkout) / BUNDLE]
    bundle = next((path for path in candidates if path.is_file()), None)
    if bundle is None:
        print("Terminal UI files are missing. Run `hermes pm install` in a source checkout or reinstall "
              "the runtime package. Use `hermes --cli` to continue in this terminal.")
        return None
    node = _node(environ, env)
    if node is None:
        print("Node.js is required for the TUI but `node` was not found. Install it from https://nodejs.org (run "
              "`hermes doctor` for the install hint for your OS), then retry `hermes --tui`. To keep working now, "
              "run `hermes --cli`.")
        return None
    env["NODE_ENV"] = env.get("NODE_ENV") or "production"
    # OpenTUI's native core is reached through Node's FFI (Node >= 26.4; pm ships 26.12).
    return [node, "--experimental-ffi", "--no-warnings", str(bundle)]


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
