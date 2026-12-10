"""`hermes -z PROMPT`: one turn, the final reply on stdout, nothing else.

`run(prompt, home, options) -> int` is the seam the entry point calls. It reads the home's config
once, pins the tool surface and the system prompt, stores the session in `state.db` (source
`oneshot`, like the old one-shot), runs one turn and prints the answer. Exit 0 when the turn
answered, 1 when it failed. `Unsupported` is raised before anything is written when the config
needs a part of the core that is not in the new tree yet, so the entry point can hand the
command to the old one.

No gateway is started: the old one-shot went through a background gateway (3551045907, a
migration toward one session authority) and nothing it prints depends on that daemon.
"""
from __future__ import annotations

import os
import sys
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from hermes_core.clock import Instant
from hermes_core.config.env import EnvFile
from hermes_core.config.store import Config, ConfigStore
from hermes_core.home import Home
from hermes_agent.agent.prompt.build import Extras
from hermes_agent.agent.prompt.build import build as build_prompt
from hermes_agent.agent.prompt.environment import toolchain_line
from hermes_agent.agent.prompt.facts import wants_toolchain
from hermes_agent.agent.prompt.types import PromptInputs
from hermes_agent.agent.transcript import RowMeta, Transcript
from hermes_agent.agent.turn import Conversation, End, EndReason, Limits, run_turn
from hermes_agent.model.resolve import RouteError, RouteProblem, resolve
from hermes_agent.model.types import Route, Usage
from hermes_agent.store.records import MessageRecord, SessionRecord, UsageDelta
from hermes_agent.store.sessions import SessionStore, open_state
from hermes_agent.tools.skills.sync import ensure_bundled
from hermes_agent.tools.surface import ToolSurface
from hermes_agent.tools.surface import build as build_surface
from hermes_agent.tools.types import ConversationState, SurfaceContext, ToolContext


class Unsupported(Exception):
    """The config needs something the new core does not serve yet; nothing was written."""


@dataclass(frozen=True, slots=True)
class OneshotOptions:
    cwd: Path | None = None                        # default: the process's working directory
    model: str | None = None                       # `-m` override of model.default
    provider: str | None = None                    # `--provider` override of model.provider
    reasoning: str | None = None                   # `--reasoning` override of agent.reasoning_effort
    toolsets: tuple[str, ...] | None = None        # `-t`; None = the platform default
    environ: Mapping[str, str] | None = None       # default: os.environ
    started: float | None = field(default=None, compare=False)


def run(prompt: str, home: Home, options: OneshotOptions = OneshotOptions()) -> int:
    environ = _environ(home, options.environ if options.environ is not None else os.environ)
    config = ConfigStore(home.path).load(lookup=environ.get)
    route = _route(config, options, environ)
    started = options.started if options.started is not None else time.time()
    cwd = (options.cwd or Path.cwd()).resolve()
    with ThreadPoolExecutor(2) as side:
        # The toolchain probe spawns Pythons (~0.25 s); it overlaps the skills sync, the surface
        # build and opening state.db instead of delaying the first request.
        toolchain = side.submit(toolchain_line, environ) if wants_toolchain(config, environ) else None
        version = side.submit(_code_version)
        surface, scratch = _pin_surface(home, config, environ, route, options)
        store = SessionStore(open_state(home.path))
        snapshot = build_prompt(PromptInputs(
            home=home, cwd=cwd, scratch=scratch, config=config, environ=environ, model=route.model,
            provider=route.provider, platform="cli", session_id=None, started=Instant(started),
            tool_names=frozenset(surface.names)),
            Extras(oneshot=True, toolchain=toolchain.result() if toolchain else ""))
    session_id = f"{datetime.fromtimestamp(started):%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
    record = SessionRecord(
        id=session_id, source="oneshot", model=route.model, started_at=started, cwd=str(cwd),
        profile_name=home.profile.name, user_id=None, system_prompt=snapshot.text,
        tool_surface=surface.to_json(version.result()), billing_provider=route.provider,
        billing_base_url=route.endpoint.url)
    try:
        conversation = Conversation(
            route=route, surface=surface, transcript=Transcript(snapshot.text, _Sink(store, record)),
            tools=ToolContext(home=home, cwd=cwd, environ={**environ, "TMPDIR": str(scratch)}, config=config,
                              session_id=session_id, platform="cli", state=ConversationState()),
            environ=environ)
        end = run_turn(conversation, prompt, _limits(config))
    finally:
        store.db.close()
    return _report(end)


def _pin_surface(home: Home, config: Config, environ: Mapping[str, str], route: Route,
                 options: OneshotOptions) -> tuple[ToolSurface, Path]:
    """Sync bundled skills (the index and skill tools read the home's copy), then pin tools[]."""
    ensure_bundled(home, config=config, environ=environ)
    surface = build_surface(SurfaceContext(platform="cli", model=route.model, provider=route.provider, oneshot=True,
                                           config=config, environ=environ, enabled_toolsets=options.toolsets))
    return surface, home.mkdir("cache", "scratch")


def _code_version() -> str:
    """The code identity a tools[] pin records; the old reader compares it before reusing a pin."""
    from importlib import metadata

    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "0.0.0"


def _report(end: End) -> int:
    if end.reason is EndReason.ANSWER:
        sys.stdout.write(end.text + "\n")
        sys.stdout.flush()
        return 0
    sys.stderr.write(f"hermes: {end.error or end.reason.value}\n")
    return 1


def _environ(home: Home, base: Mapping[str, str]) -> dict[str, str]:
    """The process environment with the home's `.env` over it: the user's file beats a stale
    shell export, as in the old loader."""
    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(base)
    except FileNotFoundError:
        dotenv = {}
    return {**base, **dotenv}


def _route(config: Config, options: OneshotOptions, environ: Mapping[str, str]) -> Route:
    section: Any = config.get("model")
    section = dict(section) if isinstance(section, dict) else {"default": section}
    if options.model:
        section["default"] = options.model
    if options.provider:
        section["provider"] = options.provider
    try:
        agent = dict(config.get("agent") or {})
        if options.reasoning:
            agent["reasoning_effort"] = options.reasoning
        return resolve(section, agent, environ)
    except RouteError as error:
        if error.problem is RouteProblem.UNSUPPORTED:
            raise Unsupported(str(error)) from error
        raise


def _limits(config: Config) -> Limits:
    raw = config.get("agent.max_turns")
    try:
        cap = int(raw) if raw is not None and str(raw).strip().lower() not in ("none", "unlimited", "inf") else 0
    except ValueError:
        cap = 0
    retries = config.get("agent.api_max_retries")
    return Limits(max_iterations=cap if cap > 0 else None, max_retries=int(retries) if retries is not None else 3)


def _delta(usage: Usage | None) -> UsageDelta | None:
    if usage is None:
        return None
    return UsageDelta(api_calls=1, input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens,
                      cache_read_tokens=usage.cache_read_tokens, reasoning_tokens=usage.reasoning_tokens)


class _Sink:
    """Stores each transcript row as it is appended. The session row is written with the first
    message, and a reply's usage with the reply: one commit per row (each commit is an fsync)."""

    def __init__(self, store: SessionStore, record: SessionRecord) -> None:
        self.store, self.record, self.created = store, record, False

    def __call__(self, message: Mapping[str, Any], meta: RowMeta) -> None:
        row = MessageRecord(
            role=message["role"], content=message.get("content"), timestamp=time.time(),
            tool_calls=tuple(message.get("tool_calls") or ()), tool_call_id=message.get("tool_call_id"),
            tool_name=meta.call.name if meta.call else None, finish_reason=meta.finish)
        if not self.created:
            self.store.create(self.record, row)
            self.created = True
            return
        self.store.append(self.record.id, row, _delta(meta.usage))


def main(argv: list[str]) -> int:
    """`python -m hermes_agent.agent.oneshot -z PROMPT` until the entry point routes `-z` here."""
    from hermes_core.home import resolve as resolve_home
    from hermes_core.home import set_process_home

    if len(argv) != 2 or argv[0] not in ("-z", "--oneshot"):
        sys.stderr.write("usage: python -m hermes_agent.agent.oneshot -z PROMPT\n")
        return 2
    home = resolve_home(os.environ)
    set_process_home(home)
    code = run(argv[1], home)
    if os.environ.get("HERMES_ASSERT_NEW") == "1":
        code = _assert_new(code)
    return code


def _assert_new(code: int) -> int:
    """Fail when any module of the old tree was imported: a `new` command runs in one tree."""
    root = Path(__file__).resolve().parents[2]
    new = {"hermes_core", "hermes_agent", "pm"}
    old = {path.stem for path in root.iterdir()
           if (path.suffix == ".py" or (path / "__init__.py").exists()) and path.stem not in new}
    loaded = sorted(name for name in sys.modules if name.partition(".")[0] in old)
    if loaded:
        sys.stderr.write(f"HERMES_ASSERT_NEW: old modules loaded: {', '.join(loaded[:20])}\n")
        return 70
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
