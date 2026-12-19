"""browser_exec: run the model's Python against a real browser through browser-harness.

Where the harness connects is decided per call, in `main`'s order: an operator's own `BU_CDP_URL` /
`BU_CDP_WS`; the CDP override (`/browser connect`, `BROWSER_CDP_URL`, `browser.cdp_url`); the hybrid
local sidecar when the code names a private URL under a cloud provider; Browser Use's own cloud browser
when its key is set (the harness starts it); another cloud provider's session; else the local engine.
"""

import ipaddress
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from hermes.core.redact import Mode, OneTimeCodes, Redacted, Redactor, RedactPolicy
from hermes.core.scalars import parse_bool
from hermes.tools.browser import harness, real_profile, screenshot
from hermes.tools.browser import session as _state
from hermes.tools.browser.local import LaunchError
from hermes.tools.browser.session import (
    LOCAL_SUFFIX,
    PROVIDER_CLASS,
    REAL_PROFILE_SUFFIX,
    BrowserConnection,
    BrowserState,
    Kind,
)
from hermes.tools.browser.settings import BROWSER_USE, Settings
from hermes.tools.browser.urls import CODE_URL, PRIVATE, Gate
from hermes.tools.exec.environment import active
from hermes.tools.net import UrlPolicy, WebsitePolicy
from hermes.tools.registry.types import ImagePart, Status, TextPart, ToolContext, ToolOutcome

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT, MIN_TIMEOUT, MAX_TIMEOUT = 300, 5, 1800
_STDERR_CAP = 4000
_SESSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_TASK_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_IMAGE = re.compile(r"((?:[A-Za-z]:[\\/]|/)[^\s\"']+?\.(?:png|jpe?g|webp))", re.IGNORECASE)
# A named session on a shared browser (a CDP override) pins itself to a tab it made, once per daemon:
# a fresh daemon attaches to the browser's first page, which a sibling session may already hold.
_OWN_TAB = """\
def _hermes_own_tab():
    import os, tempfile
    from browser_harness import _ipc
    name = os.environ.get("BU_NAME", "default")
    try:
        daemon = _ipc.pid_path(name).read_text().strip() or "0"
    except OSError:
        daemon = "0"
    marker = os.path.join(tempfile.gettempdir(), f"hermes-bu-owntab-{os.getuid()}-{name}-{daemon}")
    if os.path.exists(marker):
        return
    try:
        target = cdp("Target.createTarget", url="about:blank").get("targetId")
        if target:
            switch_tab(target)
    except Exception:
        pass
    try:
        os.close(os.open(marker, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600))
    except OSError:
        pass
_hermes_own_tab()
del _hermes_own_tab
"""


def _error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


@dataclass
class Route:
    env: dict[str, str]
    sidecar: bool
    activate: str = screenshot.NEVER
    private_browser: bool = False       # the browser serves only this session name
    supervise: str = ""                 # the ws endpoint the supervisor attaches to
    note: str | None = None
    real_profile: bool = False          # `local=true` under a cloud provider got the user's own browser
    extra: dict[str, Any] = field(default_factory=dict)


def _cdp_env(env: dict[str, str], url: str) -> None:
    env["BU_CDP_URL" if url.startswith(("http://", "https://")) else "BU_CDP_WS"] = url


def _session_route(ctx: ToolContext, state: BrowserConnection, settings: Settings, key: str,
                   route: Route) -> str | None:
    cloud = settings.cloud
    try:
        session = state.session(ctx, settings, key)
    except LaunchError as exc:
        if key.endswith(REAL_PROFILE_SUFFIX):
            # `local=true` promised the user's own machine: a profile that cannot load runs on a fresh LOCAL
            # browser (the sidecar, which never loads the profile), never the cloud one.
            base = key.removesuffix(REAL_PROFILE_SUFFIX)
            logger.warning("real-profile unavailable for %s, using a fresh local browser: %s", base, exc)
            state.real_profile_fell_back.add(base)
            route.note, route.sidecar = real_profile.fallback_note(str(exc)), True
            return _session_route(ctx, state, settings, base + LOCAL_SUFFIX, route)
        if settings.engine == "lightpanda" and (cloud is None or key.endswith(LOCAL_SUFFIX)):
            return (f"Lightpanda could not be started: {exc} Set browser.engine to auto to use local Chrome, or switch "
                    "backends via `hermes tools` → Browser Automation.")
        if cloud is not None and not key.endswith(LOCAL_SUFFIX):
            return (f"Cloud browser provider {PROVIDER_CLASS[cloud.name]} failed to provide a session: {exc}. "
                    "Fix the provider configuration or switch backends via `hermes tools` → Browser Automation.")
        return (f"The local browser could not be started: {exc} "
                "Run `hermes tools` → Browser Automation to (re)install Chromium, or switch backends.")
    _cdp_env(route.env, session.cdp_url)
    if session.kind is Kind.CLOUD:
        route.activate = screenshot.ALWAYS
        route.private_browser = bool(route.env.get("BU_NAME") not in (None, "default"))
    else:
        shared = session.local is None or session.shared_profile
        route.private_browser = not (session.kind is Kind.CHROMIUM and shared)
    if session.real_profile_note:
        route.note = session.real_profile_note
    route.real_profile = key.endswith(REAL_PROFILE_SUFFIX)
    if session.fallback_reason:
        logger.warning("browser_exec: %s failed (%s); using local Chromium for this session",
                       PROVIDER_CLASS.get(cloud.name if cloud else "", ""), session.fallback_reason)
    if session.kind is not Kind.LIGHTPANDA and session.cdp_url.startswith(("ws://", "wss://")):
        route.supervise = session.cdp_url
    return None


def _route(ctx: ToolContext, state: BrowserConnection, settings: Settings, name: str, local: bool,
           sidecar: bool, env: dict[str, str]) -> tuple[Route, str | None]:
    route = Route(env, sidecar)
    if env.get("BU_CDP_URL") or env.get("BU_CDP_WS"):
        return route, None
    if local and not settings.real_profile:
        return route, ("local=true was requested but browser.use_real_profile is off. Enable it in config.yaml "
                       "(browser.use_real_profile: true) or the desktop Settings → Browser section, then retry.")
    if settings.cdp_override:
        url = _state.resolve_cdp(settings.cdp_override, ctx)
        _cdp_env(env, url)
        route.sidecar = False
        route.supervise = url if url.startswith(("ws://", "wss://")) else ""
        return route, None
    base = f"bu-named-{name}" if name else ctx.session_id or "browser-exec-default"
    if local and settings.cloud is not None:
        # The user's own browser even under a cloud backend (the consent-gated `local`); without `local` the
        # session layer makes the one real-profile-or-fresh decision for a local backend.
        if base not in state.real_profile_fell_back:
            return route, _session_route(ctx, state, settings, base + REAL_PROFILE_SUFFIX, route)
        route.sidecar = True
    if route.sidecar:
        return route, _session_route(ctx, state, settings, base + LOCAL_SUFFIX, route)
    cloud = settings.cloud
    if cloud is not None and cloud.name == BROWSER_USE and not cloud.managed \
            and (ctx.environ.get("BROWSER_USE_API_KEY") or "").strip():
        route.private_browser, route.activate = True, screenshot.IF_CLOUD
        return route, None
    return route, _session_route(ctx, state, settings, base, route)


def _workspace(ctx: ToolContext) -> str | None:
    if ws := (ctx.environ.get("BH_AGENT_WORKSPACE") or "").strip():
        return ws
    safe = _TASK_SAFE.sub("_", ctx.session_id or "default")[:80] or "default"
    try:
        path = Path(ctx.home.path) / "cache" / "browser-use" / "workspace" / safe
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.debug("browser_exec workspace unavailable: %s", exc)
        return None
    return str(path)


def _screenshot(stdout: str, since: float) -> str | None:
    for path in reversed(_IMAGE.findall(stdout or "")):
        try:
            if os.path.isfile(path) and os.path.getmtime(path) >= since - 1:
                return path
        except OSError:
            continue
    return None


def _timed_out(limit: int, finished: tuple[str, ...], in_flight: str | None) -> str:
    """The answer to a run stopped at its deadline: what it did, what it may have done, and never a bare "retry" (a
    re-run would click submit a second time). Harness item 61; `main` says only to retry with a larger timeout."""
    shown = finished[-12:]
    steps = "".join(f"\n  done: {step}" for step in shown)
    if len(finished) > len(shown):
        steps = f"\n  ({len(finished) - len(shown)} earlier steps done)" + steps
    if in_flight is not None:
        steps += f"\n  may or may not have happened: {in_flight}"
    report = (f" Page-changing steps of this run:{steps}" if steps
              else " No page-changing step had started.")
    return (f"browser-use exec timed out after {limit}s and was stopped; the browser may still be finishing its last "
            f"step.{report}\nBefore running anything again, check the page (page_info(), or read the form) and run "
            "only the steps that did not happen: repeating a submit, a payment or a message sends it twice. For long "
            f"work use a larger timeout_s (max {MAX_TIMEOUT}), or split it into several calls that append to workspace "
            "files — anything already written to the workspace is preserved.")


def _clamp(value: Any) -> int:
    try:
        return max(MIN_TIMEOUT, min(int(value), MAX_TIMEOUT))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT


def redactor(ctx: ToolContext, state: BrowserState) -> Redactor:
    """The vault's values masked wherever they appear; its one-time codes only as whole runs until they expire.
    A result's page is not known here, so a code is checked in every browser result (`OneTimeCode.current`)."""
    enabled = parse_bool(ctx.config.get("security.redact_secrets"), True)
    codes = OneTimeCodes(state.codes, origin=None, now=time.time())
    return Redactor(RedactPolicy(enabled=enabled), sorted(state.secrets), codes=codes)


def masker(ctx: ToolContext) -> Callable[[str], str]:
    """What a browser result passes through before the model reads it: secrets force-masked, and every value
    browser_vault filled in this conversation (read at each call, so a fill made after this was built counts)."""

    def mask(text: str) -> str:
        return str(redactor(ctx, _state.of(ctx.state)).redact(text, Mode(force=True))) if text else text

    return mask


def _verdict(code: str, gate: Gate, settings: Settings) -> tuple[str | None, bool]:
    """One pass over the code's URL literals: the refusal, and whether the call runs on the sidecar.
    Each URL's routing answer is computed once and feeds both (a rebinding host asked twice could
    relax the floor and still be sent to the cloud)."""
    sidecar = False
    for url in CODE_URL.findall(code):
        local = bool(not settings.cdp_override and settings.cloud is not None and settings.auto_local
                     and gate.is_private(url))
        sidecar = sidecar or local
        if (refused := gate.refusal(url, sidecar=local)) is not None:
            return refused.error, sidecar
    return None, sidecar


def browser_exec(args: dict[str, Any], ctx: ToolContext) -> str | ToolOutcome:
    code = str(args.get("code") or "")
    if not code.strip():
        return _error("No code provided. Pass Python that uses the pre-imported helpers, e.g. "
                      "new_tab(\"https://example.com\") then print(page_info()).")
    state = _state.of(ctx.state)
    with state.activity(ctx) as (run, settings):
        return _drive(ctx, state, run, settings, code, args)


def _drive(ctx: ToolContext, state: BrowserState, run: BrowserConnection, settings: Settings,
           code: str, args: dict[str, Any]) -> str | ToolOutcome:
    gate = Gate(UrlPolicy.from_settings(ctx.config, ctx.environ), WebsitePolicy.load(ctx.config.user, ctx.home.path),
                settings.local_backend)
    blocked, sidecar = _verdict(code, gate, settings)
    if blocked:
        note = _loopback_elsewhere(code, ctx) if blocked == PRIVATE else None
        return _error(f"{blocked}. {note}" if note else blocked)
    if not harness.available():
        return _error("browser-harness is missing from Hermes's Python environment. Run `hermes update` to re-sync it.")
    name = str(args.get("session") or "")
    if name and not _SESSION.match(name):
        return _error(f"Invalid session name {name!r}: use 1-64 letters, digits, dashes, or underscores (e.g. 'r7k2').")
    route_key = f"bu-named-{name}" if name else ctx.session_id
    if not CODE_URL.search(code):
        sidecar = run.sidecar_routes.get(route_key, False)
    workspace = _workspace(ctx)
    env = harness.environ(ctx, name=name or "default", workspace=workspace, namespace=run.namespace)
    route, error = _route(ctx, run, settings, name, bool(args.get("local")), sidecar, env)
    if error:
        return _error(error)
    run.sidecar_routes[route_key] = route.sidecar
    if route.real_profile:     # its own daemons: the cloud route's must stay on the cloud browser
        env["BU_NAME"] = f"_rp_{name or 'default'}"[:64]
    elif route.sidecar:
        env["BU_NAME"] = f"_local_{name or 'default'}"[:64]
    if name and not route.private_browser:
        code = _OWN_TAB + code
    cloud = settings.cloud
    if "BU_AUTOSPAWN" not in env and cloud is not None and cloud.name == BROWSER_USE and not cloud.managed \
            and env.get("BROWSER_USE_API_KEY"):
        env["BU_AUTOSPAWN"] = "1"
    return _run(ctx, state, run, settings, route, code, args, workspace, name, route_key)


def _run(ctx: ToolContext, state: BrowserState, run: BrowserConnection, settings: Settings, route: Route,
         code: str, args: dict[str, Any], workspace: str | None, name: str, route_key: str) -> str | ToolOutcome:
    ctx.check_profile()
    scrub = redactor(ctx, state)
    supervisor = run.supervise(ctx, route.supervise, settings, lambda t: scrub.redact(t, Mode(force=True))) \
        if route.supervise else None
    daemon = harness.daemon_of(route.env)
    ctx.check_profile()
    with run.lock:
        if run.closed or ctx.cancel.is_set:
            return _error("Browser connection closed or interrupted.")
        run.daemons.add(daemon)
    timeout = _clamp(args.get("timeout_s", DEFAULT_TIMEOUT))
    started = time.time()
    journal = ctx.home.mkdir("cache", "browser-use", "journals") / f"{uuid.uuid4().hex}.jsonl"
    try:
        done = harness.execute(ctx, route.env, code, timeout, route.activate, journal)
        steps = screenshot.journal_of(journal)
    except OSError as exc:
        return _error(f"Failed to launch browser-use CLI: {exc}")
    finally:
        journal.unlink(missing_ok=True)
        if run.closed:
            harness.stop_daemon(daemon)
    if run.closed:
        return _error("Browser connection closed or interrupted.")
    if supervisor is not None:
        supervisor.driven_target = harness.current_target(daemon) or supervisor.driven_target
    if done.timed_out:
        return _error(str(scrub.redact(_timed_out(timeout, *steps), Mode(force=True))))
    if done.interrupted:
        return _error("browser_exec was interrupted.")
    stdout = done.output.decode("utf-8", "replace")
    result = _result(ctx, state, scrub, route, done.returncode, stdout, done.stderr, workspace, name, route_key,
                     started)
    if note := _loopback_elsewhere(code, ctx):
        result["loopback_note"] = note
    return _with_screenshot(ctx, result) or json.dumps(result, ensure_ascii=False)


def _loopback(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _loopback_elsewhere(code: str, ctx: ToolContext) -> str | None:
    """Harness item 60: the browser runs on this computer, so `localhost` is this computer's. A server the agent
    started in an isolated terminal (a container, a VM, another machine) listens on that environment's own loopback,
    which this browser cannot reach: say so once the call names a loopback URL, rather than let the model read a
    connection error as a broken server."""
    env = active(ctx.state)
    if env is None or not env.backend.caps.isolated or not any(_loopback(u) for u in CODE_URL.findall(code)):
        return None
    return (f"localhost here is this computer's, but your terminal runs in the {env.backend.name} environment: a "
            "server started there listens on that environment's own localhost, which this browser cannot reach. "
            "Check it from the terminal (curl), or publish its port to this computer and open that.")


def _with_screenshot(ctx: ToolContext, result: dict[str, Any]) -> ToolOutcome | None:
    """The call's screenshot handed to a model that sees pictures in a tool result, sized for the
    conversation to keep; None (the JSON alone) anywhere else or when it cannot be read."""
    shot = result.get("screenshot_path")
    if not ctx.pictures or not shot:
        return None
    from hermes.tools.media.vision import embed
    from hermes.tools.media.vision.source import sniff

    try:
        raw = Path(shot).read_bytes()
        url, _scale = embed(raw, sniff(raw) or "image/png", ctx)
    except Exception as exc:  # a screenshot that cannot be attached leaves its path in the text
        logger.debug("Native screenshot attach failed (falling back to text): %s", exc)
        return None
    text = json.dumps(result, ensure_ascii=False)
    attached = f"{text}\n\nThe screenshot from this call is attached — inspect it with your native vision."
    return ToolOutcome(text, Status.OK, (TextPart(attached), ImagePart(url)))


def _result(ctx: ToolContext, state: BrowserState, scrub: Redactor, route: Route, code: int, stdout: str,
            stderr_raw: bytes, workspace: str | None, name: str, route_key: str, started: float) -> dict[str, Any]:
    result: dict[str, Any] = {"success": code == 0, "exit_code": code,
                              "output": str(scrub.redact(stdout, Mode(force=True)))}
    if workspace:
        result["workspace"] = workspace
    if name:
        result["session"] = name
    if route.note and route_key not in state.noted:
        state.noted.add(route_key)
        result["real_profile_unavailable"] = route.note
    stderr: Redacted = scrub.redact(stderr_raw.decode("utf-8", "replace").strip(), Mode(force=True))
    if stderr:   # cut only after the mask: a cut through a raw secret leaves a fragment no rule knows (TS11)
        result["stderr"] = stderr if len(stderr) <= _STDERR_CAP else stderr[:_STDERR_CAP] + "\n… (stderr truncated)"
    if shot := _screenshot(stdout, started):
        result["screenshot_path"] = shot
    return result
