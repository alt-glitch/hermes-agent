"""``hermes tern [flags]``: tern's own launcher (the plugin's ``[[cli]]`` command).

It parses its flags, picks the session (``-r``, ``-c``, or the pane's own after a crash, ``panes.py``),
and runs ``node frontend/dist/entry.js`` as a child with the terminal inherited. What the frontend
needs is one :class:`LaunchSpec`, as JSON in :data:`LAUNCH_ENV`. The frontend dials this profile's Hermes
itself with the spec's ``hermes`` command (``CliContext.hermes``), so it uses this install and this
profile. The launch policy (model, provider, toolsets, skills, yolo, …) is the spec's ``create``.

When the terminal does not answer the Tern Surface Protocol handshake, the frontend exits
:data:`NO_TSP_EXIT`. The launcher then says so and exits: ``hermes tern`` runs only in Tern.

After a quit it prints how to resume the session. The frontend writes the session it shows to the spec's
``session_file``, because the pane's own record (``panes.py``) is removed on a quit.
"""

import argparse
import contextlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from hermes_plugin import CliContext, Sessions

from . import panes

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"

# frontend/src/entry.ts NO_TSP: the terminal never answered the TSP handshake.
NO_TSP_EXIT = 75
# V8 heap for long sessions, as Hermes gives its own TUI (unless NODE_OPTIONS sets one).
HEAP_MB = 8192
# What `-c` continues, in order: a session a frontend created on the shared gateway (stored as
# source `local`, created by `tui`), then a classic CLI session.
CONTINUE_SOURCES = (("tui",), ("cli",))
# The variable the frontend reads its LaunchSpec from (frontend/src/config/env.ts).
LAUNCH_ENV = "HERMES_TERN_LAUNCH"
# Exit codes of a quit (`/quit`, Ctrl+C), when the resume hint is printed.
QUIT_CODES = (0, 130)

# Launch flags a shell can export instead of passing (as `hermes chat` reads them).
ENV_FLAGS = {"yolo": "HERMES_YOLO_MODE", "ignore_rules": "HERMES_IGNORE_RULES", "accept_hooks": "HERMES_ACCEPT_HOOKS"}

def _turns(raw: str) -> int:
    if raw.strip().lower() in {"none", "null", "unlimited", "infinite", "infinity", "inf", "∞"}:
        return 0
    return int(raw)


S = argparse.SUPPRESS
# (flags, argparse options). SUPPRESS defaults: a flag left out keeps the value Hermes' top-level
# parser put on the namespace (`hermes -m x tern`).
FLAGS: list[tuple[tuple[str, ...], dict[str, Any]]] = [
    (("-r", "--resume"), dict(metavar="SESSION", help="resume a session by id or title")),
    (("-c", "--continue"), dict(dest="continue_last", nargs="?", const=True, metavar="NAME",
                                help="continue the last session here, or the one titled NAME")),
    (("-m", "--model"), dict(help="the model for a new session")),
    (("--provider",), dict(help="the provider for a new session")),
    (("-t", "--toolsets"), dict(help="comma-separated toolsets")),
    (("-s", "--skills"), dict(action="append", help="skills to preload (repeat or comma-separate)")),
    (("-q", "--query"), dict(help="the first prompt")),
    (("--image",), dict(metavar="PATH", help="an image to attach to the first prompt")),
    (("--max-turns",), dict(dest="max_turns", type=_turns, metavar="N", help="the turn limit of a new session")),
    (("--yolo",), dict(action="store_true", help="skip command approvals")),
    (("--ignore-rules",), dict(dest="ignore_rules", action="store_true",
                               help="skip AGENTS.md, SOUL.md, memory and preloaded skills")),
    (("--checkpoints",), dict(action="store_true", help="file checkpoints for /rollback")),
    (("--pass-session-id",), dict(dest="pass_session_id", action="store_true", help="tell the model its session id")),
    (("--accept-hooks",), dict(dest="accept_hooks", action="store_true", help="run shell hooks without asking")),
    (("-v", "--verbose"), dict(action="store_true", help="verbose tool progress")),
    (("-Q", "--quiet"), dict(action="store_true", help="no tool progress")),
    (("--new",), dict(action="store_true",
                             help="a new session, where the pane would resume its last one")),
    (("-w", "--worktree"), dict(action="store_true", help="run the session in a new git worktree of this repository")),
]


def arguments(parser: argparse.ArgumentParser) -> None:
    for names, options in FLAGS:
        parser.add_argument(*names, default=S, **options)


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _opt(args: argparse.Namespace, name: str) -> Any:
    return getattr(args, name, None)


def _skills(args: argparse.Namespace) -> list[str]:
    raw = _opt(args, "skills") or []
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    seen: dict[str, None] = {}
    for item in items:
        for name in str(item).replace("\n", ",").split(","):
            if name.strip():
                seen.setdefault(name.strip(), None)
    return list(seen)


# ── The session to open ──────────────────────────────────────────────────────────────────────


def resolve_session(sessions: Sessions, name_or_id: str) -> str | None:
    """The id of the session ``name_or_id`` names (an id, a unique id prefix such as the one the quit
    summary prints, or a title), at its compression tip; None when none does."""
    return sessions.resolve(name_or_id)


def latest_session(sessions: Sessions) -> str | None:
    """A TUI or CLI chat in this workspace first, then the most recent one anywhere."""
    for workspace in (Path.cwd(), None):
        for sources in CONTINUE_SOURCES:
            if found := sessions.latest(sources, workspace=workspace, resumable=True):
                return found
    return None


def _session_cwd(sessions: Sessions, session_id: str) -> str | None:
    facts = sessions.get(session_id)
    cwd = (facts.cwd if facts else "").strip()
    return cwd if cwd and os.path.isdir(cwd) else None


def pick_session(args: argparse.Namespace, sessions: Sessions) -> str | None:
    """``-r`` (kept as typed when it names nothing: the frontend then says the session is not found), or ``-c``."""
    if resume := _opt(args, "resume"):
        return resolve_session(sessions, resume) or resume
    named = _opt(args, "continue_last")
    if isinstance(named, str):
        found = resolve_session(sessions, named)
        if not found:
            print(f"hermes tern: no session titled or with id {named!r}", file=sys.stderr)
            sys.exit(1)
        return found
    if named:
        found = latest_session(sessions)
        if not found:
            print("hermes tern: no previous session to continue; `hermes sessions list` shows them", file=sys.stderr)
            sys.exit(1)
        return found
    return None


# ── What the frontend is handed ──────────────────────────────────────────────────────────────


def create_options(args: argparse.Namespace) -> dict[str, Any]:
    """The launch policy as ``session.create`` fields (the shared gateway freezes them with a new session)."""
    options: dict[str, Any] = {"source": "tui", "cwd": os.getcwd()}
    if _opt(args, "model") or _opt(args, "provider"):
        options["model"] = {name: _opt(args, name) or "" for name in ("model", "provider")}
    if toolsets := _opt(args, "toolsets"):
        options["toolsets"] = [t.strip() for t in str(toolsets).split(",") if t.strip()]
    if skills := _skills(args):
        options["skills"] = skills
    if (turns := _opt(args, "max_turns")) is not None:
        options["max_turns"] = turns
    for field in ("yolo", "ignore_rules", "checkpoints", "pass_session_id", "accept_hooks"):
        if _opt(args, field) or _truthy(os.environ.get(ENV_FLAGS.get(field, ""))):
            options[field] = True
    return options


def node_binary(ctx: CliContext) -> str | None:
    """Node as Hermes finds it for its TUI: an explicit ``HERMES_NODE``, then the one Hermes provisions, then PATH."""
    explicit = ctx.environ.get("HERMES_NODE")
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    found = ctx.plugin.program("node")
    return str(found) if found else shutil.which("node")


def launch_spec(args: argparse.Namespace, resume: str | None, restored: str | None, launch_cwd: str,
                ctx: CliContext, session_file: str) -> LaunchSpec:
    cwd = os.getcwd()
    return LaunchSpec(
        hermes=list(ctx.hermes), session_file=session_file, cwd=cwd, pane_cwd=launch_cwd,
        create=create_options(args), session_cwd=cwd, resume=resume or "", restored=bool(restored),
        query=_opt(args, "query") or "", image=_opt(args, "image") or "", worktree=bool(_opt(args, "worktree")),
        tool_progress="verbose" if _opt(args, "verbose") else "off" if _opt(args, "quiet") else "")


def frontend_env(spec: LaunchSpec, ctx: CliContext) -> dict[str, str]:
    """This process's environment for the frontend, with the spec in LAUNCH_ENV (replacing an outer launch's)."""
    env = dict(ctx.environ)
    env.update({
        "HERMES_HOME": str(ctx.home),
        LAUNCH_ENV: json.dumps(asdict(spec)),
        "NODE_ENV": env.get("NODE_ENV") or "production",
    })
    tokens = env.get("NODE_OPTIONS", "").split()
    if not any(t.startswith("--max-old-space-size=") for t in tokens):
        tokens.append(f"--max-old-space-size={HEAP_MB}")
    env["NODE_OPTIONS"] = " ".join(tokens)
    return env


@dataclass(frozen=True)
class LaunchSpec:
    """What the frontend starts with. Field names are the JSON keys env.ts reads."""

    hermes: list[str]
    """Hermes' ``hermes_command()``: how to run this Hermes (the gateway attach, a sidebar)."""
    session_file: str
    """Where the frontend writes the session it shows, for the quit summary."""
    cwd: str
    """The folder the frontend runs in: a resume has moved to the session's."""
    pane_cwd: str
    """Where ``hermes tern`` started, before a resume moved: the pane file records it."""
    create: dict[str, Any]
    """The launch flags as ``session.create`` fields."""
    session_cwd: str = ""
    """The folder new sessions start in; "" lets the gateway choose (a remote terminal backend)."""
    resume: str = ""
    """The session to open first; "" starts a new one."""
    restored: bool = False
    """``resume`` is the pane's own conversation, resumed after its program died (the frontend says so)."""
    query: str = ""
    """``-q``: the first prompt."""
    image: str = ""
    """``--image``: an absolute path, attached to the first prompt."""
    worktree: bool = False
    """Run this launch, including an explicit resume, in the new checkout."""
    tool_progress: str = ""
    """``verbose`` (``-v``) or ``off`` (``-Q``), pinned on each new session; "" keeps the profile's."""


def _shown_session(session_file: str) -> str | None:
    """The session the frontend showed last, from the file it writes on every change."""
    with contextlib.suppress(OSError, ValueError, AttributeError):
        return str(json.loads(Path(session_file).read_text()).get("session_id") or "").strip() or None
    return None


def run(args: argparse.Namespace, ctx: CliContext) -> int:
    bundle = ctx.plugin.root / "frontend" / "dist" / "entry.js"
    if not bundle.is_file():
        print(f"hermes tern: {bundle} is missing; reinstall the plugin", file=sys.stderr)
        return 1
    sessions = ctx.plugin.sessions
    if image := _opt(args, "image"):
        # Read here: a resume may move to the session's folder.
        args.image = os.path.abspath(os.path.expanduser(image))
    launch_cwd = os.getcwd()
    node = node_binary(ctx)
    if not node:
        print("hermes tern: Node.js was not found; install it from https://nodejs.org (`hermes doctor` shows how)",
              file=sys.stderr)
        return 1
    resume = pick_session(args, sessions)
    restored = panes.plan(ctx.plugin.data_dir, sessions, fresh=bool(_opt(args, "new")), explicit=bool(resume))
    resume = restored or resume
    if _opt(args, "worktree") and sys.stdin.isatty() and sys.stdout.isatty():
        if ctx.new_worktree is None:
            print("hermes tern: update Hermes to use --worktree", file=sys.stderr)
            return 1
        try:
            checkout = ctx.new_worktree(Path(launch_cwd))
            os.chdir(checkout)
        except (OSError, ValueError) as error:
            print(f"hermes tern: cannot create a worktree: {error}", file=sys.stderr)
            return 1
        print(f"Worktree retained for this session: {checkout}", file=sys.stderr)
    elif resume and (cwd := _session_cwd(sessions, resume)) and os.path.realpath(cwd) != os.path.realpath(launch_cwd):
        os.chdir(cwd)
    code, shown, session_file = None, resume, None
    try:
        fd, session_file = tempfile.mkstemp(prefix="hermes-tern-session-", suffix=".json")
        os.close(fd)
        env = frontend_env(launch_spec(args, resume, restored, launch_cwd, ctx, session_file), ctx)
        try:
            code = subprocess.call([node, str(bundle)], env=env)
        except KeyboardInterrupt:
            code = 130
        shown = _shown_session(session_file) or resume
        if code in QUIT_CODES and shown and sessions.get(shown):
            profile = ctx.plugin.profile
            prefix = "hermes" if profile == "default" else f"hermes -p {shlex.quote(profile)}"
            print(f"\nResume this session with: {prefix} tern -r {shlex.quote(shown)}")
    finally:
        if os.getcwd() != launch_cwd:
            os.chdir(launch_cwd)
        if session_file:
            with contextlib.suppress(OSError):
                os.unlink(session_file)
    if code == NO_TSP_EXIT:
        print("hermes tern: this terminal did not answer the Tern Surface Protocol, so it is not a Tern pane "
              "this program can draw in. Run `hermes tern` in Tern (https://stencil.so/tern), or use `hermes chat`.",
              file=sys.stderr)
        code = 1
    return code
