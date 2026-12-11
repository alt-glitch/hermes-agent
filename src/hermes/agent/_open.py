"""What opening a session reads and pins: environment, config and route (`Setup`), then the tool
surface and the system prompt (`pin`), and the sink that stores each transcript row."""
from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent._turn import Limits
from hermes.agent.prompt.build import Extras
from hermes.agent.prompt.build import build as build_prompt
from hermes.agent.prompt.environment import toolchain_line
from hermes.agent.prompt.facts import wants_toolchain
from hermes.agent.prompt.types import PromptInputs
from hermes.agent.transcript import RowMeta
from hermes.core.clock import Instant
from hermes.core.config.env import EnvFile
from hermes.core.config.layers import effective
from hermes.core.config.store import Config, ConfigStore
from hermes.core.home import Home
from hermes.core.scalars import parse_bool, parse_int
from hermes.model import (
    AuthSnapshot,
    AuthStore,
    Caller,
    ChatRequest,
    RetryPolicy,
    Route,
    RouteRequest,
    Usage,
    auxiliary_request,
    complete,
    fallback_chain,
    parse_reasoning,
    resolve,
)
from hermes.store import MessageRecord, SessionRecord, SessionStore, UsageDelta, open_state
from hermes.tools import (
    ConversationState,
    Provisioner,
    SurfaceContext,
    ToolContext,
    ToolSurface,
    build_surface,
    sync_bundled_skills,
)

if TYPE_CHECKING:
    from hermes.agent.session import SessionOptions
    from hermes.agent.titles import Source
    from hermes.plugins import Plugins
    from hermes.tools import ToolHooks, ToolSpec

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Setup:
    """What opening reads before it knows whether the session is new or resumed."""

    home: Home
    environ: Mapping[str, str]
    config: Config
    route: Route
    store: SessionStore
    packages: Provisioner
    options: SessionOptions
    plugins: Plugins | None = None     # the profile's plugins (`hermes.plugins`); None when it has none


@dataclass(frozen=True, slots=True)
class Pinned:
    """The prefix every request of the conversation repeats, until a compaction re-pins it."""

    surface: ToolSurface
    prompt: str
    version: str                       # the code identity recorded with the tools[] pin
    prefix: str | None = None          # the prompt's stable tier: its own cache breakpoint on the Messages wire

    @property
    def tools_document(self) -> str:
        return self.surface.to_json(self.version)


def setup(home: Home, environ: Mapping[str, str], options: SessionOptions, packages: Provisioner) -> Setup:
    environ = _with_dotenv(home, environ)
    if options.ignore_user_config:
        config = Config(effective({}, lookup=environ.get), {})
    else:
        config = ConfigStore(home.path).load(lookup=environ.get)
    route = _route(config, options, environ, AuthStore.at(home.path).read())
    return Setup(home, environ, config, route, SessionStore(open_state(home.path)), packages, options,
                 _plugins(home, environ, options))


def _plugins(home: Home, environ: Mapping[str, str], options: SessionOptions) -> Plugins | None:
    """The profile's plugins, read from their manifests (no plugin is imported here). A profile with no
    plugin folder costs one listdir; `--ignore-user-config` and `--safe-mode` run without plugins."""
    from hermes.plugins import has_any

    if options.ignore_user_config or not has_any(home):
        return None
    from hermes.plugins._shared import shared

    return shared(home, environ, Path.cwd())


def _with_dotenv(home: Home, base: Mapping[str, str]) -> dict[str, str]:
    """The process environment with the home's `.env` over it: the user's file beats a stale
    shell export."""
    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(base)
    except FileNotFoundError:
        dotenv = {}
    return {**base, **dotenv}


def _route(config: Config, options: SessionOptions, environ: Mapping[str, str], auth: AuthSnapshot) -> Route:
    return resolve(_route_request(config, options), environ, auth=auth)


def title(setup: Setup, text: str) -> tuple[str, Source] | None:
    """`main`'s model title for *text*: one request to the `title_generation` side route, thinking
    off, no tools; None when titling is switched off or the reply is not a title. Raises
    `ModelError` and `RouteError` (a host logs them: the derived title stays)."""
    from hermes.agent import titles

    section = config_section(setup.config, "auxiliary", "title_generation")
    if not parse_bool(section.get("enabled"), True) or not parse_bool(section.get("model_upgrade_enabled"), True):
        return None
    main = _route_request(setup.config, setup.options)
    aux = replace(auxiliary_request(setup.config.data, "title_generation", main), reasoning=parse_reasoning("none"))
    route = resolve(aux, setup.environ, auth=AuthStore.at(setup.home.path).read())
    language = str(section.get("language") or "").strip()
    request = ChatRequest(titles.messages(text, language), (), max_tokens=titles.MAX_TOKENS,
                          extra_body={"response_format": titles.RESPONSE_FORMAT})
    reply = complete(route, request, setup.environ)
    return titles.judge(reply.text, reply.reasoning or "")


def config_section(config: Config, *path: str) -> Mapping[str, Any]:
    value = config.get(path)
    return value if isinstance(value, Mapping) else {}


def _route_request(config: Config, options: SessionOptions) -> RouteRequest:
    section: Any = config.get("model")
    section = dict(section) if isinstance(section, dict) else {"default": section}
    if options.model:
        section["default"] = options.model
    if options.provider:
        section["provider"] = options.provider
    agent = dict(config.get("agent") or {})
    if options.reasoning:
        agent["reasoning_effort"] = options.reasoning
    return RouteRequest.from_section(section, agent)


def surface(setup: Setup) -> ToolSurface:
    """Sync the bundled skills first: the skills index and the skill tools read the home's copy."""
    sync_bundled_skills(setup.home, config=setup.config, environ=setup.environ)
    options, child = setup.options, setup.options.child
    built = build_surface(SurfaceContext(
        platform=child.surface_platform if child else options.platform, model=setup.route.model,
        provider=setup.route.provider, oneshot=options.oneshot, config=setup.config, environ=setup.environ,
        enabled_toolsets=options.toolsets, disabled_toolsets=child.disabled_toolsets if child else (),
        packages=setup.packages, plugin_specs=_plugin_specs(setup)))
    if child is None:
        return built
    return replace(built, tools=tuple(t for t in built.tools if t["function"]["name"] not in child.dropped_tools))


def _plugin_specs(setup: Setup) -> tuple[ToolSpec, ...]:
    if setup.plugins is None:
        return ()
    from hermes.plugins import tool_specs

    specs, clashes = tool_specs(setup.plugins)
    for clash in clashes:
        log.warning("%s", clash)
    return specs


def _plugin_sections(setup: Setup, session_id: str, cwd: Path) -> tuple[tuple[str, str], ...]:
    if setup.plugins is None or setup.options.child is not None:
        return ()
    from hermes_plugin import PromptFacts

    from hermes.plugins import prompt_sections

    options = setup.options
    return prompt_sections(setup.plugins, PromptFacts(session_id=session_id, platform=options.platform,
                                                      source=options.source, client=options.source, cwd=str(cwd),
                                                      model=setup.route.model))


def pin(setup: Setup, session_id: str, cwd: Path, started: float, now: float | None = None) -> Pinned:
    """Build the tool surface and the system prompt for a conversation started at *started*, as
    of *now* (a rebuild at a compaction; None: the start)."""
    options = setup.options
    with ThreadPoolExecutor(2) as side:
        # The toolchain probe spawns Pythons (~0.13 s); it overlaps the skills sync and the
        # surface build instead of delaying the first request.
        probe = side.submit(toolchain_line, setup.environ) if wants_toolchain(setup.config, setup.environ) else None
        version = side.submit(_code_version)
        tools = surface(setup)
        snapshot = build_prompt(PromptInputs(
            home=setup.home, cwd=cwd, scratch=scratch(setup.home), config=setup.config, environ=setup.environ,
            model=setup.route.model, provider=setup.route.provider, platform=options.platform,
            session_id=session_id, started=Instant(started), tool_names=frozenset(tools.names)),
            Extras(oneshot=options.oneshot, pass_session_id=options.pass_session_id, toolsets=_live_toolsets(tools),
                   skip_context_files=options.ignore_rules or options.child is not None,
                   skip_memory=options.child is not None, toolchain=probe.result() if probe else "",
                   now=Instant(now) if now is not None else None,
                   plugin_sections=_plugin_sections(setup, session_id, cwd)))
        return Pinned(tools, snapshot.text, version.result(), snapshot.tier("stable") or None)


def _live_toolsets(tools: ToolSurface) -> frozenset[str]:
    """The toolsets the surface serves (a skill's `fallback_for_toolsets: [web]` hides it while web is
    served; the web toolset's tools are `web_search`/`web_extract`, never `web`), plus the tool names,
    which the skill conditions also accept."""
    return frozenset(tools.names) | {tools.toolsets[name] for name in tools.names if name in tools.toolsets}


def scratch(home: Home) -> Path:
    return home.mkdir("cache", "scratch")


def tool_context(setup: Setup, session_id: str, cwd: Path) -> ToolContext:
    state = ConversationState()
    state.approvals.yolo = setup.options.yolo
    return ToolContext(home=setup.home, cwd=cwd, environ={**setup.environ, "TMPDIR": str(scratch(setup.home))},
                       config=setup.config, session_id=session_id, platform=setup.options.platform,
                       state=state, packages=setup.packages, oneshot=setup.options.oneshot,
                       hooks=_tool_hooks(setup))


def _tool_hooks(setup: Setup) -> ToolHooks | None:
    if setup.plugins is None or not setup.plugins.any_hooks:
        return None
    from hermes.plugins._bind_hooks import ToolHookBridge

    hooks = setup.plugins.hooks()
    return ToolHookBridge(hooks) if hooks.wants("tool.before") or hooks.wants("tool.after") else None


def _code_version() -> str:
    """The code identity a tools[] pin records; a reader compares it before reusing the pin."""
    from importlib import metadata

    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "0.0.0"


def caller(setup: Setup, limits: Limits) -> Caller:
    """The conversation's way to the model: its route, the fallback chain (a child's own scoped
    chain is the delegation's business), the credential store, and the retry budget."""
    config = setup.config.data
    chain = () if setup.options.child else fallback_chain(config, setup.environ)
    policy = RetryPolicy.from_config(config)
    policy = RetryPolicy(max(limits.max_retries, 1), policy.recovery_cycles)
    return Caller(setup.route, setup.environ, store=AuthStore.at(setup.home.path), chain=chain, policy=policy,
                  config=config)


def limits(config: Config, options: SessionOptions) -> Limits:
    """`agent.max_turns`; a delegated child's budget is its own (`delegation.max_iterations`)."""
    raw = config.get("agent.max_turns")
    if options.child is not None:
        return Limits(max_iterations=options.child.max_iterations,
                      max_retries=parse_int(config.get("agent.api_max_retries"), 3, lo=0))
    unlimited = raw is None or str(raw).strip().lower() in ("none", "unlimited", "inf")
    cap = 0 if unlimited else parse_int(raw, 0)
    return Limits(max_iterations=cap if cap > 0 else None,
                  max_retries=parse_int(config.get("agent.api_max_retries"), 3, lo=0))


def wire(message: MessageRecord) -> dict[str, Any]:
    row: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        row["tool_calls"] = list(message.tool_calls)
    if message.tool_call_id is not None:
        row["tool_call_id"] = message.tool_call_id
    return row


def record(row: Mapping[str, Any], meta: RowMeta | None = None, *, summary: bool = False) -> MessageRecord:
    usage = meta.usage if meta else None
    return MessageRecord(
        role=row["role"], content=row.get("content"), timestamp=time.time(),
        tool_calls=tuple(row.get("tool_calls") or ()), tool_call_id=row.get("tool_call_id"),
        tool_name=meta.call.name if meta and meta.call else None, finish_reason=meta.finish if meta else None,
        reasoning=meta.reasoning if meta else None, uid=meta.uid if meta else None,
        token_count=usage.prompt_tokens + usage.completion_tokens if usage else None, summary=summary)


def _delta(usage: Usage | None) -> UsageDelta | None:
    if usage is None:
        return None
    return UsageDelta(api_calls=1, input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens,
                      cache_read_tokens=usage.cache_read_tokens, reasoning_tokens=usage.reasoning_tokens)


class Sink:
    """Stores each transcript row as it is appended, then tells *stored* its id. A new session's row
    is written with its first message, and a reply's usage with the reply: one commit (one fsync)
    per row."""

    def __init__(self, store: SessionStore, session: SessionRecord, *, created: bool,
                 stored: Callable[[Mapping[str, Any], int, str], None]) -> None:
        self.store, self.session, self.created, self.stored = store, session, created, stored

    def __call__(self, row: Mapping[str, Any], meta: RowMeta) -> None:
        if meta.uid is None:
            meta = replace(meta, uid=uuid.uuid4().hex)
        message = record(row, meta)
        if self.created:
            message_id = self.store.append(self.session.id, message, _delta(meta.usage))
        else:
            message_id = self.store.create(self.session, message)
            self.created = True
        self.stored(row, message_id, message.uid or "")
