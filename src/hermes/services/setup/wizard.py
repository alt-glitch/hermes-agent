"""`hermes setup` as steps: the first-run chooser and its branches, the full and Blank Slate walks, the
reconfigure wizard of an existing home, `--quick`, `--portal`, `--reset`, and one section by name.

Each function is a flow (see `flow`): it says `main`'s words through `ctx`, asks through `ask`, and
writes through `files.apply` at the points where `main` saves, so the files come out in `main`'s order.
"""

import enum
import os
import shutil
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from hermes.agent.census import provider_metric
from hermes.core.config import layers
from hermes.core.endpoint import provider_id
from hermes.core.home import Home, account_home
from hermes.core.metrics import NO_THANKS, OFFER_CHOICES, OFFER_TEXT, OFFER_TITLE, REASK_NOTE, Consent, SetupCompleted
from hermes.plugins import Plugins, terminal_choices
from hermes.services.migrate.agents import NOT_HERE, detect, importer_installed
from hermes.services.setup import current, model_setup
from hermes.services.setup.changes import ClearEnv, Reset, SetEnv, SetValue, Stamp
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Ending, Flow, Interrupted, ask, sections
from hermes.services.setup.steps import (
    Choice,
    Confirmed,
    Line,
    Note,
    Outcome,
    Picked,
    SignedIn,
    SignIn,
    SignInFailed,
    Skip,
    Text,
    Tone,
    Typed,
    YesNo,
    env_name,
)
from hermes.store.metrics import consent_answered

DOCS = "https://hermes-agent.nousresearch.com/docs"
_BORDER_TOP = "┌─────────────────────────────────────────────────────────┐"
_BORDER_MID = "├─────────────────────────────────────────────────────────┤"
_BORDER_END = "└─────────────────────────────────────────────────────────┘"
CANCELLED = (Line(""), Line("  Setup cancelled. Remaining sections were not changed.", Tone.INFO))


class Request(enum.Enum):
    """What a client asked for: `hermes setup` and its flags, one section, or `hermes model`."""

    SETUP = "setup"
    QUICK = "quick"
    RECONFIGURE = "reconfigure"
    PORTAL = "portal"
    MODEL = "model"  # `hermes model`
    SECTION_MODEL = "section:model"
    SECTION_TTS = "section:tts"
    SECTION_TERMINAL = "section:terminal"
    SECTION_GATEWAY = "section:gateway"
    SECTION_TOOLS = "section:tools"
    SECTION_TELEMETRY = "section:telemetry"
    SECTION_AGENT = "section:agent"


SECTION_LABELS = {
    Request.SECTION_MODEL: "Model & Provider",
    Request.SECTION_TTS: "Text-to-Speech",
    Request.SECTION_TERMINAL: "Terminal Backend",
    Request.SECTION_GATEWAY: "Messaging Platforms (Gateway)",
    Request.SECTION_TOOLS: "Tools",
    Request.SECTION_TELEMETRY: "Shared Metrics",
    Request.SECTION_AGENT: "Agent Settings",
}


def banner(ctx: Ctx, *lines: str) -> None:
    ctx.say()
    for line in (_BORDER_TOP, *lines, _BORDER_END):
        ctx.say(line, Tone.BANNER)


def _picked(answer: object) -> int:
    assert isinstance(answer, Picked)
    return answer.index


def choice(ctx: Ctx, title: str, options: tuple[str, ...], default: int, key: str, description: str = "") -> Flow[int]:
    """`main`'s setup `prompt_choice`: the menu, then a blank line."""
    answer = yield from ask(Choice(title, options, default, description), key)
    ctx.say()
    return _picked(answer)


def yes_no(question: str, default: bool, key: str, description: str = "") -> Flow[bool]:
    answer = yield from ask(YesNo(question, default, description), key)
    assert isinstance(answer, Confirmed)
    return answer.yes


def prompt(question: str, default: str, key: str) -> Flow[str]:
    """`main`'s setup `prompt`: "question [default]: ", Enter gives the default; Ctrl+C leaves (exit 1)."""
    label = f"{question} [{default}]: " if default else f"{question}: "
    answer = yield from ask(Text(label, default), key)
    if isinstance(answer, Skip):
        raise Interrupted
    assert isinstance(answer, Typed)
    return answer.text.strip() or default


# -- the run ------------------------------------------------------------------------------------------


def setup(ctx: Ctx, request: Request, *, interactive: bool = True, reset: bool = False,
          cli: bool = False) -> Flow[Ending]:
    """`hermes setup` with its flags, or one section. Without a terminal (or `--non-interactive`) the
    guidance only, after the backup and the reset as `main` orders them."""
    files = Files(ctx.home)
    backup = _pre_setup_backup(files)
    if reset:
        files.apply(Reset())
        ctx.success("Configuration reset to defaults.")
        if backup:
            ctx.info(f"Previous config backed up to: {backup}")
    if not interactive:
        guidance(ctx, "Running in a non-interactive environment (no TTY detected).")
        return Ending(Outcome.REFUSED)
    if request is Request.PORTAL:
        yield from portal(ctx, files)
        return Ending()
    if request in SECTION_LABELS:
        yield from section(ctx, files, request)
        return Ending()
    if existing(ctx, files):
        yield from _reconfigure(ctx, files, request, backup)
        return Ending()
    banner(ctx, "│             ☤ Hermes Agent Setup Wizard                │", _BORDER_MID,
           "│  Let's configure your Hermes Agent installation.       │",
           "│  Press Ctrl+C at any time to exit.                     │")
    ctx.say()
    if request in (Request.QUICK, Request.RECONFIGURE):
        ctx.info("No existing configuration found — running first-time setup.", None)
    from hermes.services.setup import welcome

    if cli:
        another_agent(ctx)
    yield from first_time(ctx, files, backup, offer_trial=not cli or welcome.eligible(ctx.home, ctx.environ))
    return Ending()


def existing(ctx: Ctx, files: Files) -> bool:
    """`main`'s "existing installation": OpenRouter's key or a custom base URL, or a login marked active."""
    now = current.read(files.store, ctx.environ)
    if now.value("OPENROUTER_API_KEY") or now.value("OPENAI_BASE_URL"):
        return True
    from hermes.model import AuthStore

    return AuthStore.at(files.home).read().active_provider is not None


def _reconfigure(ctx: Ctx, files: Files, request: Request, backup: Path | None) -> Flow[None]:
    banner(ctx, "│             ☤ Hermes Agent Setup Wizard                │", _BORDER_MID,
           "│  Let's configure your Hermes Agent installation.       │",
           "│  Press Ctrl+C at any time to exit.                     │")
    if request is Request.QUICK:
        yield from sections(ctx, [("Quick Setup", lambda: quick(ctx, files))])
        yield from offer_sharing(ctx, files)
        return
    ctx.header("Reconfigure", gap=True)
    ctx.success("You already have Hermes configured.")
    ctx.info("Running the full wizard — each prompt shows your current value.",
             "Press Enter to keep it, or type a new value to change it.", "",
             "Tip: jump straight to a section with 'hermes setup model|terminal|",
             "     gateway|tools|agent', or fill only missing items with --quick.")
    yield from full(ctx, files, is_existing=True, backup=backup)


def another_agent(ctx: Ctx) -> None:
    """`main`'s "Coming from another agent?" step of a first-time terminal setup (setup_agent_import.py), before
    the chooser. The `agent-importers` plugin that imports is left out of this version (operator, 2026-12-13), so
    a setup that finds another agent's setup says what it found and that it is not imported, and goes on; with a
    plugin this Hermes can run, it names the command that imports. Nothing of the other agent is read."""
    account = account_home(ctx.environ)
    found = detect(account)
    if not found:
        return
    ctx.header("Coming from another agent?", gap=True)
    ctx.info("Found on this computer: " + ", ".join(
        f"{source.label} ({str(where).replace(str(account), '~', 1)})" for source, where in found) + ".")
    if importer_installed(ctx.home):
        ctx.info("Import it after setup with: " + " or ".join(f"hermes migrate {s.name}" for s, _ in found))
    else:
        ctx.info(NOT_HERE)


_POWER = (
    ("free", "Free, start now — no account, no API key"),
    ("portal", "Sign in to Nous Portal — 300+ models + web, image, browser tools"),
    ("own", "Use my own API key or a subscription (ChatGPT, OpenCode Go, …)"),
)
_MODES = (
    "Full setup — walk through every provider, tool & option yourself",
    "Blank Slate — everything off except the bare minimum; opt in to each capability",
)


def first_time(ctx: Ctx, files: Files, backup: Path | None, *, offer_trial: bool) -> Flow[None]:
    """Offer the trial only when available. A failed claim still offers both sign-up paths."""
    power = _POWER if offer_trial else _POWER[1:]
    labels = tuple(label for _key, label in power) + _MODES
    pick = yield from choice(ctx, "How do you want to power Hermes?", labels, 0, "chooser")
    if pick < len(power):
        key, label = power[pick]
        yield from _quick_first(ctx, files, key, label)
    elif pick == len(power):
        yield from full(ctx, files, is_existing=False, backup=backup)
    else:
        yield from sections(ctx, [(_MODES[1], lambda: blank_slate(ctx, files))])
        yield from offer_sharing(ctx, files)


def _quick_first(ctx: Ctx, files: Files, key: str, label: str) -> Flow[None]:
    """One answer to the chooser, then the recommended defaults and the primer."""
    def body() -> Flow[None]:
        free = yield from _power(ctx, files, key)
        recommended_defaults(ctx, files)
        files.apply(Stamp())
        primer(ctx, files, free=free)

    yield from sections(ctx, [(label, body)])
    files.finish()
    yield from offer_sharing(ctx, files)


def _power(ctx: Ctx, files: Files, key: str) -> Flow[bool]:
    """True when the welcome model will serve the first chat."""
    if key == "free":
        action = SignIn(provider_id("nous"), "Free tier", "hermes setup", activate_if_unset=False, welcome=True)
        answer = yield from ask(action, "signin.welcome")
        if isinstance(answer, SignedIn):
            ctx.success("Free tier ready: nous/welcome. No account or API key needed.")
            return True
        if isinstance(answer, SignInFailed):
            for line in answer.lines:
                ctx.warning(line)
        rest = _POWER[1:]
        pick = yield from choice(ctx, "Set up a model another way:", tuple(label for _k, label in rest), 0,
                                 "chooser.other")
        key = rest[pick][0]
    if key == "portal":
        ctx.header("Nous Portal", gap=True)
        ctx.info("One subscription, 300+ models, plus the Tool Gateway:",
                 "  web search, image generation, TTS, browser automation.",
                 "Sign up: https://portal.nousresearch.com/manage-subscription", None)
        yield from nous(ctx, files)
    else:
        yield from model_section(ctx, files)
    return False


def nous(ctx: Ctx, files: Files) -> Flow[bool]:
    """`main`'s Nous Portal step: sign in unless signed in already, then a Nous model. False when the
    sign-in did not complete (its words and the retry command are said)."""
    if not model_setup.signed_in(files, "nous"):
        ctx.say("Not logged into Nous Portal. Starting login...")
        ctx.say()
        answer = yield from ask(SignIn(provider_id("nous"), "Nous Portal", "hermes portal"), "signin.nous")
        if not isinstance(answer, SignedIn):
            if isinstance(answer, SignInFailed):
                ctx.say()
                for line in answer.lines:
                    ctx.say(line)
            ctx.say("Sign-in did not complete; run `hermes portal` to try again.")
            return False
    return (yield from model_setup.after_sign_in(ctx, files, model_setup.facts("nous")))


def recommended_defaults(ctx: Ctx, files: Files) -> None:
    files.apply(ClearEnv(env_name("HERMES_MAX_ITERATIONS")))
    files.apply(SetValue(("agent", "max_turns"), 150), SetValue(("compression", "enabled"), True),
                SetValue(("compression", "threshold"), 0.5))
    ctx.success("Applied recommended defaults:")
    ctx.info("  Max iterations: 150", "  Compression threshold: 0.50", "  Run `hermes setup agent` later to customize.")


_PRIMER = (
    ("hermes model", "switch model or provider (your own key, a subscription, local models)"),
    ("hermes setup gateway", "chat from Telegram, Discord, Slack, WhatsApp…"),
    ("hermes tools", "turn tools on or off"),
    ("hermes desktop", "open the desktop app"),
    ("hermes setup", "the full wizard, any time"),
)


def primer(ctx: Ctx, files: Files, *, free: bool) -> None:
    """The end of a first run: which model Hermes will use, then where to go next."""
    now = current.read(files.store, ctx.environ)
    ctx.say()
    if free:
        ctx.success("Hermes is ready. Model: nous/welcome (free)")
    elif model_setup.active_provider(now, files):
        ctx.success(f"Hermes is ready. Model: {now.model}" if now.model else "Hermes is ready.")
    else:
        ctx.warning("No model is set up yet, so Hermes cannot chat. Pick one with: hermes model")
    ctx.say()
    ctx.say("  When you want more:", Tone.HEADER)
    width = max(len(cmd) for cmd, _ in _PRIMER) + 4
    for cmd, what in _PRIMER:
        ctx.say(f"    {cmd.ljust(width)}{what}")
    ctx.say()
    ctx.say("  Start chatting:  hermes")
    ctx.say()


# -- the full walk ---------------------------------------------------------------------------------------


def full(ctx: Ctx, files: Files, *, is_existing: bool, backup: Path | None) -> Flow[None]:
    ctx.header("Configuration Location")
    ctx.info(f"Config file:  {files.store.config_path}", f"Secrets file: {files.store.env_path}",
             f"Data folder:  {ctx.home}", f"Install dir:  {_install_dir()}", None,
             "You can edit these files directly or use 'hermes config edit'")
    if not is_existing:
        recommended_defaults(ctx, files)
    yield from sections(ctx, [
        ("Model & Provider", lambda: model_section(ctx, files)),
        ("Terminal Backend", lambda: terminal_section(ctx, files)),
        ("Messaging Platforms", lambda: gateway_section(ctx, files)),
        ("Tools", lambda: tools_section(ctx, files, first=not is_existing)),
    ])
    files.apply(Stamp())
    if backup is not None and backup.exists():
        ctx.info(f"Previous config backed up to: {backup}", "If setup changed a value you customized, restore it with:",
                 f"  cp {backup} {files.store.config_path}")
    summary(ctx, files)
    files.finish()
    yield from offer_sharing(ctx, files)


def _install_dir() -> str:
    return str(Path(__file__).resolve().parents[4])


def model_section(ctx: Ctx, files: Files) -> Flow[None]:
    ctx.header("Inference Provider")
    ctx.info("Choose how to connect to your main chat model.", f"   Guide: {DOCS}/integrations/providers", None)
    yield from model_setup.choose(ctx, files)
    files.apply(Stamp())  # main's setup_model_provider saves at its end, whatever was chosen


# -- terminal backend --------------------------------------------------------------------------------------

_BACKENDS = (
    ("local", "Local - run directly on this machine (default)"),
    ("docker", "Docker/Podman - isolated container with configurable resources"),
    ("modal", "Modal - serverless cloud sandbox"),
    ("ssh", "SSH - run on a remote machine"),
    ("daytona", "Daytona - persistent cloud development environment"),
    ("vercel_sandbox", "Vercel Sandbox - cloud microVM with snapshot filesystem persistence"),
)


def _plugin_backends(files: Files, environ: Mapping[str, str]) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Enabled plugins' terminal backends: `(name, picker label, lines to print after the pick)` (main listed each
    registered provider by its display name and printed its `setup_instructions`)."""
    plugins = Plugins.open(Home.at(files.home), environ)
    try:
        return terminal_choices(plugins)
    finally:
        plugins.close()


def terminal_section(ctx: Ctx, files: Files) -> Flow[None]:
    ctx.header("Terminal Backend")
    ctx.info("Choose where Hermes runs shell commands and code.",
             "This affects tool execution, file access, and isolation.",
             f"   Guide: {DOCS}/user-guide/configuration#terminal-backend-configuration", None)
    present = current.read(files.store, ctx.environ).terminal
    plugged = _plugin_backends(files, ctx.environ)
    rows = (*_BACKENDS, *((name, label) for name, label, _lines in plugged))
    options = (*(label for _key, label in rows), f"Keep current ({present})")
    pick = yield from choice(ctx, "Select terminal backend:", options, len(rows), "terminal.backend")
    if pick == len(rows):
        ctx.info(f"Keeping current backend: {present}")
        return
    backend = rows[pick][0]
    changes: list[SetValue] = [SetValue(("terminal", "backend"), backend)]
    if pick >= len(_BACKENDS):
        _name, label, lines = plugged[pick - len(_BACKENDS)]
        ctx.success(f"Terminal backend: {label.split(' - ')[0]}")
        ctx.info(*lines)
    elif backend == "local":
        ctx.success("Terminal backend: Local")
        ctx.info("Commands run directly on this machine.")
    elif backend == "docker":
        changes += yield from _docker(ctx)
    elif backend == "ssh":
        yield from _ssh(ctx, files)
    else:
        ctx.say(f"Setting up the {_BACKENDS[pick][1].split(' - ')[0]} backend is not in this build of Hermes yet.")
        ctx.say("Choose it later with `hermes setup terminal`.")
        yield from ask(Note(), f"terminal.elsewhere.{backend}")
        return
    files.apply(SetEnv(env_name("TERMINAL_ENV"), backend))
    files.apply(*changes)
    ctx.say()
    ctx.success(f"Terminal backend set to: {backend}")


def _docker(ctx: Ctx) -> Flow[list[SetValue]]:
    ctx.success("Terminal backend: Docker / Podman")
    found = shutil.which("docker") or shutil.which("podman")
    if found:
        name = "Podman" if os.path.basename(found).startswith("podman") else "Docker"
        ctx.info(f"{name} found: {found}")
    else:
        ctx.warning("Docker or Podman not found in PATH!")
        ctx.info("Install Docker: https://docs.docker.com/get-docker/ or Podman: https://podman.io/docs/installation")
    ctx.info(None, "Docker sandboxes can be protected with the egress credential firewall.",
             "It routes sandbox traffic through iron-proxy so containers receive proxy tokens "
             "instead of real API keys.",
             "   Docker only for now; Modal, SSH, Daytona and plugin backends are not wired yet.")
    if (yield from yes_no("  Enable egress firewall for Docker sandboxes?", False, "terminal.egress")):
        ctx.success("Egress firewall enabled in config")
        ctx.info("Run `hermes egress setup` then `hermes egress start` to mint tokens and launch the proxy.")
        return [SetValue(("proxy", "enabled"), True), SetValue(("proxy", "enforce_on_docker"), True)]
    ctx.info("Skipping egress firewall. You can enable it later with `hermes egress setup`.")
    return []


def _ssh(ctx: Ctx, files: Files) -> Flow[None]:
    ctx.success("Terminal backend: SSH")
    ctx.info("Run commands on a remote machine via SSH.")
    now = current.read(files.store, ctx.environ)
    home = ctx.environ.get("HOME") or str(Path.home())
    fields = (
        ("  SSH host (hostname or IP)", "TERMINAL_SSH_HOST", ""),
        ("  SSH user", "TERMINAL_SSH_USER", ctx.environ.get("USER", "")),
        ("  SSH port", "TERMINAL_SSH_PORT", "22"),
        ("  SSH private key path", "TERMINAL_SSH_KEY", str(Path(home) / ".ssh" / "id_rsa")),
    )
    host = ""
    for label, variable, fallback in fields:
        value = yield from prompt(label, now.env.get(variable) or fallback, f"terminal.ssh.{variable.lower()}")
        host = host or (value if variable == "TERMINAL_SSH_HOST" else "")
        if value and (variable != "TERMINAL_SSH_PORT" or value != "22"):
            files.apply(SetEnv(env_name(variable), value))
        elif variable == "TERMINAL_SSH_PORT" and value == "22":
            files.apply(ClearEnv(env_name(variable)))  # the default undoes an earlier non-default port
    if host and (yield from yes_no("  Test SSH connection?", True, "terminal.ssh.test")):
        ctx.info("  Testing a connection is not in this build of Hermes yet; `ssh` to the host to check it.")


# -- sections of other packages ------------------------------------------------------------------------------

def gateway_section(ctx: Ctx, files: Files) -> Flow[None]:
    from hermes.services.setup import gateway

    yield from gateway.configure(ctx, files)


def tools_section(ctx: Ctx, files: Files, *, first: bool = False) -> Flow[None]:
    from hermes.services.setup import tools

    yield from tools.configure(ctx, files, first=first)


# -- agent settings and shared metrics -------------------------------------------------------------------------

_PROGRESS_HELP = (
    "Tool Progress Display", "Controls how much tool activity is shown (CLI and messaging).",
    "  off     — Silent, just the final response",
    "  new     — Show tool name only when it changes (less noise)",
    "  all     — Show every tool call with a short preview",
    "  verbose — Full args, results, and debug logs",
    "  log     — Silent in chat; write every tool call to ~/.hermes/logs/tool_calls.log (gateway only)",
)


def agent_section(ctx: Ctx, files: Files) -> Flow[None]:
    ctx.header("Agent Settings")
    ctx.info(f"   Guide: {DOCS}/user-guide/configuration", None)
    now = current.read(files.store, ctx.environ)
    ctx.info("Maximum tool-calling iterations per conversation.", "Higher = more complex tasks, but costs more tokens.",
             f"Press Enter to keep {now.max_turns}. Use 90 for most tasks or 150+ for open exploration.")
    changes: list[SetValue] = []
    raw = yield from prompt("Max iterations", now.max_turns, "agent.max_turns")
    if not raw.lstrip("-").isdigit():
        ctx.warning("Invalid number, keeping current value")
    elif int(raw) > 0 and raw != now.max_turns:
        changes.append(SetValue(("agent", "max_turns"), int(raw)))
        files.apply(ClearEnv(env_name("HERMES_MAX_ITERATIONS")))
        ctx.success(f"Max iterations set to {int(raw)}")
    ctx.info("", *_PROGRESS_HELP)
    present = now.tool_progress
    question = "Tool progress mode" if present else "Tool progress mode (Enter keeps per-platform defaults)"
    mode = yield from prompt(question, present, "agent.tool_progress")
    if not mode and not present:
        ctx.info("Keeping each platform's default tool progress")
    elif mode.lower() in {"off", "new", "all", "verbose", "log"}:
        changes.append(SetValue(("display", "tool_progress"), mode.lower()))
        files.apply(*changes)
        changes = []
        ctx.success(f"Tool progress set to: {mode.lower()}")
    else:
        ctx.warning(f"Unknown mode '{mode}', keeping '{present or 'per-platform defaults'}'")
    ctx.header("Context Compression")
    ctx.info("Automatically summarizes old messages when context gets too long.",
             "Higher threshold = compress later (use more context). Lower = compress sooner.")
    shown = f"{now.compression:g}" if now.compression != int(now.compression) else f"{now.compression:.1f}"
    threshold = now.compression
    raw = yield from prompt("Compression threshold (0.5-0.95)", shown, "agent.compression")
    try:
        typed = float(raw)
    except ValueError:
        typed = None
    if typed is not None and 0.5 <= typed <= 0.95:
        threshold = typed
    changes += [SetValue(("compression", "enabled"), True), SetValue(("compression", "threshold"), threshold)]
    ctx.success(f"Context compression threshold set to {threshold:g}")
    files.apply(*changes)


_SHARING_TEXT = (
    "Shared metrics contain only bounded counters: activity, session length,",
    "outcomes, error classes (with a fixed-list reason when a memory write or",
    "context compression is refused, fails or is skipped), model routes and",
    "token totals, built-in tool, command and catalog names, bucketed setup",
    "counts, update and install results and timing (with a fixed-list reason",
    "and the stage when one fails; a fresh install is noted on this machine and",
    "counted only once you opt in), crashes,",
    "startup and reply speed, messaging-platform health, Desktop machine",
    "connections by type, how they sign in and start up, and whether",
    "connecting works, how Hermes gets used",
    "(agent accuracy and efficiency, active time per surface, which features and",
    "settings are used or switched off, provider setup outcomes), and coarse",
    "machine facts (RAM range, GPU type, version age and channel, updates behind,",
    "local model server yes/no), and which settings differ from their defaults, by",
    "name (for an on/off setting the name shows which way it is set, and a setting",
    "left at a value an older Hermes shipped is marked as such). Never prompts,",
    "files, paths, error text or any other setting value.",
    "", "Sharing uploads each daily package to the Nous telemetry",
    "service. Packages carry your profile-scoped install ID, a",
    "stable random UUID that identifies this profile across days",
    "(it contains no personal information and is reset by deleting",
    "the shared-metrics directory). Only packages whose entire",
    "collection period falls inside a recorded consent window are",
    "ever sent. Apart from the fresh-install note (noted on this",
    "machine and counted only once you opt in), data from before",
    "you opt in is never sent. Sharing can be turned off again at",
    "any time.",
)


def _save_sharing(files: Files, share: bool) -> None:
    files.apply(*(SetValue(path, value, always=True) for path, value in Consent.answer(share)), whole=False)
    consent_answered(files.store.config_path.parent, share)


def telemetry_section(ctx: Ctx, files: Files) -> Flow[None]:
    ctx.header("Shared Metrics")
    ctx.info(*_SHARING_TEXT)
    present = current.read(files.store, ctx.environ).sharing
    share = yield from yes_no("Send shared metrics to Nous?", present, "telemetry.share")
    _save_sharing(files, share)
    if share:
        ctx.success("Shared metrics sent to Nous once a day.")
    else:
        ctx.info("Shared metrics off.")


def offer_sharing(ctx: Ctx, files: Files) -> Flow[None]:
    """The end of every setup flow: the one-time offer when the question was never answered, then the
    run counts as completed (`main`'s `_record_setup_completed`: a user who opts in now is counted)."""
    standing = Consent.parse(files.store.user())
    if not standing.decided:
        text = (REASK_NOTE, *OFFER_TEXT) if standing.reask else OFFER_TEXT
        offer = Choice(OFFER_TITLE, tuple(label for label, _ in OFFER_CHOICES), NO_THANKS, "\n".join(text),
                       leavable=True)
        match (yield from ask(offer, "offer")):
            case Picked(index):
                share = OFFER_CHOICES[index][1]
                _save_sharing(files, share)
                outcome = "sent to Nous once a day" if share else "off"
                ctx.success(f"Shared metrics {outcome}. Change it any time with `hermes setup telemetry`.")
            case _ if standing.reask:   # left on the second asking: the recorded "No thanks" stands
                _save_sharing(files, False)
                ctx.info("Kept \"No thanks\". Change it any time with `hermes setup telemetry`.")
            case _:
                ctx.info("Not answered; Hermes will ask again. Decide any time with `hermes setup telemetry`.")
    model = layers.get(files.store.user(), "model", "provider")
    provider = provider_metric(model) if isinstance(model, str) and model.strip() else "none"
    ctx.metrics.record(SetupCompleted(provider, "cli"))


# -- sections by name, Blank Slate, quick, portal ------------------------------------------------------------


def section(ctx: Ctx, files: Files, request: Request) -> Flow[None]:
    from hermes.services.setup import tts

    label = SECTION_LABELS[request]
    banner(ctx, f"│     ☤ Hermes Setup — {label:<34s} │")
    body: dict[Request, Callable[[], Flow[None]]] = {
        Request.SECTION_MODEL: lambda: model_section(ctx, files),
        Request.SECTION_TERMINAL: lambda: terminal_section(ctx, files),
        Request.SECTION_AGENT: lambda: agent_section(ctx, files),
        Request.SECTION_TELEMETRY: lambda: telemetry_section(ctx, files),
        Request.SECTION_TTS: lambda: tts.choose(ctx, files),
        Request.SECTION_GATEWAY: lambda: gateway_section(ctx, files),
        Request.SECTION_TOOLS: lambda: tools_section(ctx, files),
    }
    yield from sections(ctx, [(label, body[request])])
    files.apply(Stamp())
    files.finish()
    if request is Request.SECTION_TOOLS:
        return
    ctx.say()
    ctx.success(f"{label} configuration complete!")


_MINIMAL = ("file", "skills", "terminal", "vision")


def blank_slate(ctx: Ctx, files: Files) -> Flow[None]:
    ctx.header("Blank Slate Setup", gap=True)
    ctx.info("Everything starts OFF. First we force-enable only what's required",
             "to run an agent, then you choose whether to stop there or walk",
             "through enabling more — opting in to exactly what you want.", "",
             "Forced on: Provider & Model, File Operations, Terminal, Vision, Skills.",
             "Everything else (web, browser, code exec, memory,",
             "delegation, cron, plugins, MCP, …) starts disabled. The",
             "essential `hermes-agent` skill is always kept so the agent",
             "can help you drive and configure Hermes itself.", None)
    ctx.header("Step 1 — Provider & Model (required)")
    yield from model_section(ctx, files)
    files.apply(Stamp())
    ctx.header("Step 2 — Terminal Backend")
    yield from terminal_section(ctx, files)
    files.apply(SetValue(("agent", "max_turns"), 90), SetValue(("agent", "disabled_toolsets"), _disabled_toolsets()),
                SetValue(("compression", "enabled"), False),
                SetValue(("memory", "memory_enabled"), False), SetValue(("memory", "user_profile_enabled"), False),
                SetValue(("platform_toolsets", "cli"), _MINIMAL),
                SetValue(("checkpoints", "enabled"), False), SetValue(("smart_model_routing", "enabled"), False))
    ctx.say()
    ctx.success("Minimal baseline applied:")
    ctx.info("  Toolsets: file, terminal, vision, skills (everything else off)",
             "  Compression, memory, checkpoints, smart routing: off")
    ctx.header("How far do you want to go?", gap=True)
    path = yield from choice(ctx, "Your minimal agent is ready. What next?", (
        "Start with everything disabled — finish now (most minimal)",
        "Walk through all configurations — opt in to tools, skills, plugins, MCP"), 0, "blank.next")
    if path == 0:
        _seed(ctx, files, full=False)
        _blank_done(ctx, files, "  Enable tools:        hermes tools", "  Enable plugins:      hermes plugins",
                    intro="Enable anything later, on demand:")
        return
    yield from _blank_walk(ctx, files)


def _blank_walk(ctx: Ctx, files: Files) -> Flow[None]:
    ctx.header("Bundled Skills", gap=True)
    ctx.info("Blank Slate ships with NO bundled skills by default.")
    if (yield from yes_no("Seed the full bundled skill catalog? (No = start with zero skills)", False, "blank.skills")):
        _seed(ctx, files, full=True)
    else:
        _seed(ctx, files, full=False)
        ctx.info("No skills seeded (except the essential `hermes-agent`",
                 "skill). A .no-bundled-skills marker keeps future",
                 "`hermes update` runs from re-injecting them. Opt back in any",
                 "time with `hermes skills opt-in --sync`.")
    ctx.header("Tools", gap=True)
    ctx.info("Pick exactly which additional toolsets to turn on.",
             "(file and terminal are already on; leave the rest off if you want", " the most minimal agent.)")
    if (yield from yes_no("Open the tool selector to enable more tools?", False, "blank.tools")):
        yield from tools_section(ctx, files)
    else:
        ctx.info("Keeping the minimal toolset. Add tools later with `hermes tools`.")
    for header, question, yes, no in (
        ("Plugins", "Review and enable built-in plugins now?",
         "Manage plugins with `hermes plugins list` / `hermes plugins install`.",
         "No plugins enabled. Add later with `hermes plugins`."),
        ("MCP Servers", "Add an MCP server now?",
         "Add servers with `hermes mcp add <name> --url ... | --command ...`.",
         "No MCP servers configured. Add later with `hermes mcp add`."),
    ):
        ctx.header(header, gap=True)
        ctx.info(yes if (yield from yes_no(question, False, f"blank.{header.lower()}")) else no)
    ctx.say()
    if (yield from yes_no("Connect a messaging platform (Telegram, Discord, …)?", False, "blank.messaging")):
        yield from gateway_section(ctx, files)
    files.apply(Stamp())
    _blank_done(ctx, files, "  Enable more tools:   hermes tools")


def _blank_done(ctx: Ctx, files: Files, tools_line: str, *extra: str, intro: str | None = None) -> None:
    ctx.say()
    ctx.success("Blank Slate setup complete — minimal agent ready.")
    ctx.info(*([intro] if intro else []), tools_line, "  Seed skills:         hermes skills opt-in --sync",
             "  Add MCP servers:     hermes mcp add", *extra, "  Tune agent settings: hermes setup agent", None)
    summary(ctx, files)
    files.finish()


def _seed(ctx: Ctx, files: Files, *, full: bool) -> None:
    from hermes.core.home import Home
    from hermes.tools.knowledge.skills import ensure_bundled
    from hermes.tools.knowledge.skills.bundled import set_opt_out

    home = Home.at(files.home)
    try:
        set_opt_out(home, not full)
        result = ensure_bundled(home, config=files.store.load(lookup=ctx.environ.get), environ=ctx.environ)
    except (OSError, ValueError) as error:
        ctx.warning(f"Skill setup step encountered an error: {error}")
        return
    if full:
        ctx.success(f"Seeded {len(result.copied)} bundled skills.")


def _disabled_toolsets() -> tuple[str, ...]:
    """Every toolset a user could have on, less the minimal four (`main`'s Blank Slate list): the checklist
    rows and plugin toolsets, and each plain toolset that is not a platform bundle, a grouping, a posture,
    or a subset of a checklist row (that row already covers it)."""
    from hermes.tools.toolsets import Table

    table = Table.load()
    keys = set(table.configurable_keys) | set(table.plugin_keys)
    rows = [table.resolve(key) for key in table.configurable_keys]
    for name, row in table.toolsets.items():
        if name.startswith("hermes-") or row.includes or row.posture:
            continue
        if name not in keys:
            tools = table.resolve(name)
            if tools and any(tools <= covered for covered in rows):
                continue
        keys.add(name)
    return tuple(sorted(keys - set(_MINIMAL)))


def quick(ctx: Ctx, files: Files) -> Flow[None]:
    """`--quick` on an existing home. Only request missing settings."""
    from hermes.services.setup.quick import missing

    ctx.header("Quick Setup — Missing Items Only", gap=True)
    now = current.read(files.store, ctx.environ)
    if not model_setup.active_provider(now, files):
        yield from model_section(ctx, files)
    if (yield from missing(ctx, files)):
        summary(ctx, files)
    else:
        ctx.success("Everything is configured! Nothing to do.")
        ctx.info(None, "Run 'hermes setup' and choose 'Full Setup' to reconfigure,",
                 "or pick a specific section from the menu.")


def portal(ctx: Ctx, files: Files) -> Flow[None]:
    banner(ctx, "│     ☤ Hermes Setup — Nous Portal (one-shot)             │")
    ctx.info(None, "  One subscription, 300+ models, plus the Tool Gateway:",
             "    web search, image generation, TTS, browser automation",
             "    — all routed through your Nous Portal sub.", None,
             "  Sign up: https://portal.nousresearch.com/manage-subscription", None)
    if (yield from nous(ctx, files)):
        ctx.say()
        ctx.success("Portal setup complete.")
        ctx.info("  Run `hermes portal info` to inspect routing.", "  Run `hermes` to start chatting.")
    yield from offer_sharing(ctx, files)


# -- the end-of-walk summary -------------------------------------------------------------------------------------


def summary(ctx: Ctx, files: Files) -> None:
    now = current.read(files.store, ctx.environ)
    if not model_setup.active_provider(now, files):
        ctx.say()
        ctx.warning("No inference provider is configured — Hermes cannot chat yet.")
        ctx.info("  Finish this one step with either of:", "    hermes model            (pick any provider/model)",
                 "    hermes setup --portal   (Nous Portal OAuth, no API key)")
    from hermes.services.setup import summary as tools_summary

    keys = {**now.env, **{k: v for k, v in ctx.environ.items() if v}}
    tools_summary.say(ctx, files.store, files.store.user(), keys, _shown_home(ctx))
    ctx.say()
    for line in ("┌─────────────────────────────────────────────────────────┐",
                 "│              ✓ Setup Complete!                          │",
                 "└─────────────────────────────────────────────────────────┘"):
        ctx.say(line, Tone.SUCCESS)
    ctx.say()
    ctx.say(f"📁 All your files are in {ctx.home}/:", Tone.HEADER)
    ctx.say()
    ctx.say(f"   Settings:  {files.store.config_path}")
    ctx.say(f"   API Keys:  {files.store.env_path}")
    ctx.say(f"   Data:      {ctx.home}/cron/, sessions/, logs/")
    ctx.say()
    rule = "─" * 60
    for title, rows in (
        ("📝 To edit your configuration:", (
            ("hermes setup", "          Re-run the full wizard"), ("hermes setup model", "    Change model/provider"),
            ("hermes setup terminal", " Change terminal backend"), ("hermes setup gateway", "  Configure messaging"),
            ("hermes setup tools", "    Configure tool providers"))),
    ):
        ctx.say(rule)
        ctx.say()
        ctx.say(title, Tone.HEADER)
        ctx.say()
        for cmd, desc in rows:
            ctx.say(f"   {cmd}{desc}")
        ctx.say()
    for cmd, desc in (("hermes config", "         View current settings"),
                      ("hermes config edit", "    Open config in your editor"),
                      ("hermes config set <key> <value>", "")):
        ctx.say(f"   {cmd}{desc}")
    ctx.say("                          Set a specific value")
    ctx.say()
    ctx.say("   Or edit the files directly:")
    ctx.say(f"   nano {files.store.config_path}")
    ctx.say(f"   nano {files.store.env_path}")
    ctx.say()
    ctx.say(rule)
    ctx.say()
    ctx.say("🚀 Ready to go!", Tone.HEADER)
    ctx.say()
    for cmd, desc in (("hermes", "              Start chatting"), ("hermes gateway", "      Start messaging gateway"),
                      ("hermes doctor", "       Check for issues")):
        ctx.say(f"   {cmd}{desc}")
    ctx.say()


def _shown_home(ctx: Ctx) -> str:
    """The home as `main` names it on screen: `~/...` under the account's home, else in full."""
    account = ctx.environ.get("HOME") or str(Path.home())
    try:
        return "~/" + ctx.home.relative_to(account).as_posix()
    except ValueError:
        return str(ctx.home)


def _pre_setup_backup(files: Files) -> Path | None:
    """`main` copies config.yaml to `backups/config/config.yaml.pre-setup.<time>` before setup changes it."""
    source = files.store.config_path
    if not source.exists():
        return None
    folder = files.home / "backups" / "config"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"config.yaml.pre-setup.{datetime.now(UTC).astimezone().strftime('%Y%m%d-%H%M%S')}"
    shutil.copy2(source, target)
    target.chmod(0o600)
    return target


def guidance(ctx: Ctx, reason: str | None) -> None:
    """`main`'s text when setup cannot ask: no terminal, or `--non-interactive`."""
    ctx.say()
    ctx.say("☤ Hermes Setup — Non-interactive mode", Tone.HEADER)
    ctx.say()
    if reason:
        ctx.info(reason)
    ctx.info("The interactive wizard cannot be used here.", None,
             "Configure Hermes using environment variables or config commands:",
             "  hermes config set model.provider custom",
             "  hermes config set model.base_url http://localhost:8080/v1",
             "  hermes config set model.default your-model-name", None,
             "Or set OPENROUTER_API_KEY (OpenRouter) / OPENAI_API_KEY (OpenAI) in your environment.",
             "Run 'hermes setup' in an interactive terminal to use the full wizard.", None)


def model_only(ctx: Ctx, files: Files | None = None) -> Flow[Ending]:
    """The provider picker for `hermes model` and `hermes fallback add`."""
    files = files or Files(ctx.home)
    yield from sections(ctx, [("Model", lambda: model_setup.choose(ctx, files))])
    return Ending()


__all__ = ["CANCELLED", "Request", "existing", "model_only", "setup"]
