"""What opening a session reads and pins: environment, config and route (`Setup`), then the tool
surface and the system prompt (`pin`), and the sink that stores each transcript row."""

import logging
import math
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent.conversation.parts import UserMessage
from hermes.agent.images import durable
from hermes.agent.memory import Memory, joining
from hermes.agent.memory import exposed as memory_exposed
from hermes.agent.prompt.build import Extras
from hermes.agent.prompt.build import build as build_prompt
from hermes.agent.prompt.environment import toolchain_line
from hermes.agent.prompt.facts import wants_toolchain
from hermes.agent.prompt.types import PromptInputs, PromptSnapshot
from hermes.agent.transcript import RowMeta
from hermes.agent.turn import Limits
from hermes.core import units
from hermes.core.clock import Instant
from hermes.core.config.env import EnvFile
from hermes.core.config.layers import effective
from hermes.core.config.store import Config, ConfigStore
from hermes.core.home import Home
from hermes.core.ids import SessionId
from hermes.core.scalars import parse_bool, parse_float, parse_int
from hermes.model import (
    ApiMode,
    AuthSnapshot,
    AuthStore,
    Caller,
    Catalog,
    ChatRequest,
    RetryPolicy,
    Route,
    RouteError,
    RouteRequest,
    Usage,
    auxiliary_request,
    catalog,
    complete,
    fallback_chain,
    parse_reasoning,
    resolve,
)
from hermes.plugins import mcp_servers
from hermes.store import MessageRecord, SessionRecord, SessionStore, UsageDelta, open_state
from hermes.tools import ConversationState, Provisioner, SurfaceContext, ToolContext
from hermes.tools.knowledge.skills.plugin_skills import PluginSkill, found
from hermes.tools.knowledge.skills.sync import ensure_bundled as sync_bundled_skills
from hermes.tools.registry.surface import ToolSurface
from hermes.tools.registry.surface import build as build_surface

if TYPE_CHECKING:
    from hermes.agent.session import SessionOptions
    from hermes.agent.titles import Source
    from hermes.core.json import JsonObject
    from hermes.plugins import Plugins
    from hermes.tools import ToolHooks, ToolSpec
    from hermes.tools.mcp.hub import Hub
    from hermes.tools.registry.types import Guardian, Sampler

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
    memory: Memory | None = None       # the external memory provider, where it may join (`hermes.agent.memory`)
    plugins: Plugins | None = None     # the profile's plugins (`hermes.plugins`); None when it has none
    memory_notice: str = ""            # the configured provider is unavailable: what the user is told
    providers: Catalog = field(default_factory=catalog)  # the provider table, with the plugins' providers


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
    plugins = _plugins(home, environ, options)
    table = _providers(plugins)
    try:
        route = (options.child.route if options.child is not None and options.child.route is not None
                 else _route(config, options, environ, AuthStore.at(home.path).read(), table))
    except RouteError as error:
        raise _explained(home, error) from error
    provider, notice = joining(options.memory if options.child is None else None, home)
    memory = Memory(provider, "", options.platform) if provider is not None else None
    return Setup(home, environ, config, route, SessionStore(open_state(home.path)), packages, options, memory,
                 plugins, memory_notice=notice, providers=table)


def _explained(home: Home, error: RouteError) -> RouteError:
    """*error* naming the unloaded previous-API plugin its provider comes from, when one does: every surface
    (one-shot, REPL, gateway, desktop and terminal UI) shows the route error, so the reason reaches them all."""
    from hermes.plugins import unloaded

    note = unloaded(home, error.provider) if error.provider else None
    return RouteError(error.problem, f"{error} ({note})", provider=error.provider) if note else error


def _providers(plugins: Plugins | None) -> Catalog:
    """The provider table with the plugins' providers, when a plugin declares one (manifests only); the
    shipped one otherwise."""
    if plugins is None or not any(entry.manifest is not None and entry.manifest.providers
                                  for entry in plugins.enabled):
        return catalog()
    from hermes.plugins.providers import catalog as with_plugins

    table, clashes = with_plugins(plugins)
    for clash in clashes:
        log.warning("a plugin's model provider %r is not offered: a provider of that id already exists", clash)
    return table


def _plugins(home: Home, environ: Mapping[str, str], options: SessionOptions) -> Plugins | None:
    """The profile's plugins, read from their manifests (no plugin is imported here). A profile with no
    plugin folder costs one listdir; `--ignore-user-config` and `--safe-mode` run without plugins."""
    from hermes.plugins import has_any

    if options.ignore_user_config or not has_any(home):
        return None
    from hermes.plugins.runtime.shared import shared

    return shared(home, environ, Path.cwd())


def _with_dotenv(home: Home, base: Mapping[str, str]) -> dict[str, str]:
    """The process environment with the home's `.env` over it: the user's file beats a stale
    shell export."""
    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(base)
    except FileNotFoundError:
        dotenv = {}
    return {**base, **dotenv}


def _route(config: Config, options: SessionOptions, environ: Mapping[str, str], auth: AuthSnapshot,
           table: Catalog | None = None) -> Route:
    return resolve(_route_request(config, options), environ, auth=auth, table=table)


def title(setup: Setup, text: str, session_id: SessionId | None = None) -> tuple[str, Source] | None:
    """`main`'s model title for *text*: one request to the `title_generation` side route, thinking
    off, no tools, its JSON schema, 512 tokens, the task's 30 s, streamed only where `main`'s side
    client streams (Messages, Responses); None when titling is switched off or the reply is not a
    title. Raises `ModelError` and `RouteError` (a host logs them: the derived title stays)."""
    from hermes.agent import titles

    section = config_section(setup.config, "auxiliary", "title_generation")
    if not parse_bool(section.get("enabled"), True) or not parse_bool(section.get("model_upgrade_enabled"), True):
        return None
    main = _route_request(setup.config, setup.options)
    aux = replace(auxiliary_request(setup.config.data, "title_generation", main), reasoning=parse_reasoning("none"))
    route = resolve(aux, setup.environ, auth=AuthStore.at(setup.home.path).read(), table=setup.providers)
    language = str(section.get("language") or "").strip()
    timeout = units.seconds(parse_float(section.get("timeout"), titles.TIMEOUT, lo=1.0))
    request = ChatRequest(titles.messages(text, language), (), session_id=session_id, max_tokens=titles.MAX_TOKENS,
                          timeout=timeout, response_format=titles.RESPONSE_FORMAT)
    reply = complete(route, request, setup.environ, stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES))
    return titles.judge(reply.text, reply.reasoning or "")


GUARDIAN_MAX_TOKENS = 16      # one word: APPROVE, DENY or ESCALATE
SIDE_TIMEOUT = 30.0           # `main`'s side-task timeout when `auxiliary.<task>.timeout` is unset


def guardian(setup: Setup) -> Guardian:
    """`approvals.mode: smart`'s reviewer (`main`'s `approval/smart.py:_smart_approve`): one request to
    the `approval` side route, temperature 0, 16 tokens, the task's timeout (30 s), thinking off unless
    `auxiliary.approval` sets `reasoning_effort` or an `extra_body.reasoning`; the reply's text. Raises
    on any failure, which the approval gate turns into asking a person."""

    def review(system: str, user: str) -> str:
        section = config_section(setup.config, "auxiliary", "approval")
        aux = auxiliary_request(setup.config.data, "approval", _route_request(setup.config, setup.options))
        extra = section.get("extra_body")
        if section.get("reasoning_effort") in (None, "") and not (isinstance(extra, Mapping) and "reasoning" in extra):
            aux = replace(aux, reasoning=parse_reasoning("none"))
        route = resolve(aux, setup.environ, auth=AuthStore.at(setup.home.path).read(), table=setup.providers)
        request = ChatRequest(({"role": "system", "content": system}, {"role": "user", "content": user}), (),
                              max_tokens=GUARDIAN_MAX_TOKENS, temperature=0.0,
                              timeout=units.seconds(parse_float(section.get("timeout"), SIDE_TIMEOUT, lo=1.0)))
        reply = complete(route, request, setup.environ, stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES))
        if not reply.text.strip():
            log.warning("smart approval: the reviewer returned an empty answer (finish %s), escalating", reply.finish)
        return reply.text

    return review


def sampler(setup: Setup) -> Sampler:
    """An MCP server's sampling request (`sampling/createMessage`, text only) answered by the `mcp` side
    route, as `main`'s `SamplingHandler` calls `call_llm(task="mcp")`: the server's system prompt first
    (Unicode tag characters removed), its messages, its token cap, the model it may name over the
    route's. Returns the reply's text and the model that answered. Raises on failure (the server is told)."""

    def sample(system: str, messages: list[tuple[str, str]], max_tokens: int, model: str | None) -> tuple[str, str]:
        from hermes.core.text import strip_unicode_tags

        section = config_section(setup.config, "auxiliary", "mcp")
        aux = auxiliary_request(setup.config.data, "mcp", _route_request(setup.config, setup.options))
        route = resolve(replace(aux, model=model) if model else aux, setup.environ,
                        auth=AuthStore.at(setup.home.path).read(), table=setup.providers)
        rows = ([{"role": "system", "content": strip_unicode_tags(system)}] if system else []) + \
            [{"role": role, "content": text} for role, text in messages]
        request = ChatRequest(tuple(rows), (), max_tokens=max_tokens,
                              timeout=units.seconds(parse_float(section.get("timeout"), SIDE_TIMEOUT, lo=1.0)))
        reply = complete(route, request, setup.environ, stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES))
        return reply.text, route.model

    return sample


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
    return RouteRequest.from_section(section, agent, config=config.data)


def surface(setup: Setup) -> ToolSurface:
    """Sync the bundled skills first: the skills index and the skill tools read the home's copy."""
    sync_bundled_skills(setup.home, config=setup.config, environ=setup.environ)
    options, child = setup.options, setup.options.child
    built = build_surface(SurfaceContext(
        platform=child.surface_platform if child else options.platform, model=setup.route.model,
        provider=setup.route.provider, oneshot=options.oneshot, config=setup.config, environ=setup.environ,
        enabled_toolsets=options.toolsets, disabled_toolsets=child.disabled_toolsets if child else (),
        packages=setup.packages, plugin_specs=_plugin_specs(setup), plugin_providers=_plugin_providers(setup),
        mcp=mcp_hub(setup, refresh=True)))
    if child is None:
        if setup.memory is not None and memory_exposed(built, options.toolsets, _disabled(setup.config)):
            return setup.memory.with_tools(built)
        return built
    return replace(built, tools=tuple(t for t in built.tools if t["function"]["name"] not in child.dropped_tools))


def mcp_hub(setup: Setup, *, refresh: bool = False) -> Hub | None:
    """The profile's MCP servers (`hermes.tools.mcp.shared`, one per home per process), reconciled with the
    config and the plugins' servers when *refresh*; None when the profile has none (nothing is imported)."""
    servers = _plugin_mcp(setup)
    if not servers and not setup.config.get("mcp_servers"):
        return None
    from hermes.tools.mcp.hub import shared

    hub = shared(setup.home, setup.environ)
    if refresh:
        hub.refresh(setup.config, extra=servers)
    return hub


def _plugin_mcp(setup: Setup) -> dict[str, JsonObject]:
    """Each enabled plugin's `[[mcp]]` rows as `mcp_servers` entries: a stdio server runs in its plugin's
    folder, the secrets it names come from the profile's environment."""
    if setup.plugins is None:
        return {}
    out: dict[str, JsonObject] = {}
    for plugin_id, server in mcp_servers(setup.plugins):
        entry: JsonObject = {"env": {name: f"${{{name}}}" for name in server.env}}
        if server.url:
            entry["url"] = server.url
        else:
            folder = setup.plugins.entry(plugin_id)
            entry.update(command=server.command, args=list(server.args))
            if folder is not None:
                entry["cwd"] = str(folder.path)
        out.setdefault(server.name, entry)
    return out


def plugin_skills(setup: Setup) -> tuple[PluginSkill, ...]:
    """The enabled plugins' skills (`[plugin] skills`), as `plugin:skill`; the first plugin to claim a name wins."""
    if setup.plugins is None:
        return ()
    out: dict[str, PluginSkill] = {}
    for entry, folder in setup.plugins.each_enabled(lambda m: (m.skills,) if m.skills else ()):
        for skill in found(entry.id, entry.path / folder):
            out.setdefault(skill.name, skill)
    return tuple(out.values())


def _plugin_providers(setup: Setup) -> frozenset[str]:
    return frozenset(pid for pid, row in setup.providers.providers.items() if row.transport is not None)


def _plugin_specs(setup: Setup) -> tuple[ToolSpec, ...]:
    if setup.plugins is None:
        return ()
    from hermes.plugins import tool_specs

    specs, clashes = tool_specs(setup.plugins)
    for clash in clashes:
        log.warning("%s", clash)
    return specs


def _plugin_sections(setup: Setup, session_id: SessionId, cwd: Path) -> tuple[tuple[str, str], ...]:
    if setup.plugins is None or setup.options.child is not None:
        return ()
    from hermes_plugin import PromptFacts

    from hermes.plugins import prompt_sections

    options = setup.options
    return prompt_sections(setup.plugins, PromptFacts(session_id=session_id, platform=options.platform,
                                                      source=options.source, client=options.source, cwd=str(cwd),
                                                      model=setup.route.model))


def pin(setup: Setup, session_id: SessionId, cwd: Path, started: float, now: float | None = None) -> Pinned:
    """Build the tool surface and the system prompt for a conversation started at *started*, as
    of *now* (a rebuild at a compaction; None: the start)."""
    with ThreadPoolExecutor(2) as side:
        # The toolchain probe spawns Pythons (~0.13 s); it overlaps the skills sync and the
        # surface build instead of delaying the first request.
        probe = side.submit(toolchain_line, setup.environ) if wants_toolchain(setup.config, setup.environ) else None
        version = side.submit(_code_version)
        tools = surface(setup)
        snapshot = prompt(setup, session_id, cwd, started, tools, probe.result() if probe else "", now)
        return Pinned(tools, snapshot.text, version.result(), snapshot.tier("stable") or None)


def prompt(setup: Setup, session_id: SessionId, cwd: Path, started: float, tools: ToolSurface, toolchain: str,
           now: float | None = None) -> PromptSnapshot:
    """The system prompt over *tools* as of *now* (None: the start), in its named sections."""
    options = setup.options
    return build_prompt(PromptInputs(
        home=setup.home, cwd=cwd, scratch=scratch(setup.home), config=setup.config, environ=setup.environ,
        model=setup.route.model, provider=setup.route.provider, platform=options.platform,
        session_id=session_id, started=Instant(started), tool_names=frozenset(tools.names)),
        Extras(oneshot=options.oneshot, pass_session_id=options.pass_session_id, toolsets=_live_toolsets(tools),
               skip_context_files=options.ignore_rules or options.child is not None,
               skip_memory=options.child is not None, toolchain=toolchain,
               now=Instant(now) if now is not None else None,
               memory_provider=setup.memory.block() if setup.memory is not None and memory_exposed(
                   tools, options.toolsets, _disabled(setup.config)) else "",
               plugin_sections=_plugin_sections(setup, session_id, cwd), plugin_skills=plugin_skills(setup)))


def _disabled(config: Config) -> tuple[str, ...]:
    raw = config.get("agent.disabled_toolsets")
    return tuple(str(name) for name in raw) if isinstance(raw, list) else ()


def _live_toolsets(tools: ToolSurface) -> frozenset[str]:
    """The toolsets the surface serves (a skill's `fallback_for_toolsets: [web]` hides it while web is
    served; the web toolset's tools are `web_search`/`web_extract`, never `web`), plus the tool names,
    which the skill conditions also accept."""
    return frozenset(tools.names) | {tools.toolsets[name] for name in tools.names if name in tools.toolsets}


def scratch(home: Home) -> Path:
    return home.mkdir("cache", "scratch")


def tool_context(setup: Setup, session_id: SessionId, cwd: Path) -> ToolContext:
    """*async_delivery*: a background process's notice can reach this conversation after its turn, which
    needs a host that runs turns between the user's (not a one-shot, cron, or a delegated child: nothing
    reads their notices once the turn is over; `main`'s `declare_stateless_channel`)."""
    state = ConversationState()
    state.approvals.yolo = setup.options.yolo
    options = setup.options
    return ToolContext(home=setup.home, cwd=cwd, environ={**setup.environ, "TMPDIR": str(scratch(setup.home))},
                       config=setup.config, session_id=session_id, platform=options.platform,
                       state=state, packages=setup.packages, oneshot=options.oneshot,
                       hooks=_tool_hooks(setup), guardian=guardian(setup), sampler=sampler(setup),
                       async_delivery=not options.oneshot and options.detached_results and options.child is None,
                       mcp=mcp_hub(setup), plugin_skills=plugin_skills(setup))


def _tool_hooks(setup: Setup) -> ToolHooks | None:
    if setup.plugins is None or not setup.plugins.any_hooks:
        return None
    from hermes.plugins.bindings.hooks import ToolHookBridge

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
    chain = setup.options.child.fallback if setup.options.child else fallback_chain(config, setup.environ)
    policy = RetryPolicy.from_config(config)
    policy = RetryPolicy(max(limits.max_retries, 1), policy.recovery_cycles)
    return Caller(setup.route, setup.environ, store=AuthStore.at(setup.home.path), chain=chain, policy=policy,
                  config=config, table=setup.providers)


def _ratio(value: object) -> float | None:
    """`agent.budget_warning_ratio`: a finite number strictly between 0 and 1 (a quoted one too), else off."""
    try:
        ratio = float(value) if isinstance(value, int | float | str) and not isinstance(value, bool) else None
    except ValueError:
        return None
    return ratio if ratio is not None and math.isfinite(ratio) and 0 < ratio < 1 else None


def limits(config: Config, options: SessionOptions) -> Limits:
    """`agent.max_turns`; a delegated child's budget is its own (`delegation.max_iterations`)."""
    raw = config.get("agent.max_turns")
    ratio = _ratio(config.get("agent.budget_warning_ratio"))
    if options.child is not None:
        return Limits(max_iterations=options.child.max_iterations, budget_warning=ratio,
                      max_retries=parse_int(config.get("agent.api_max_retries"), 3, lo=0))
    unlimited = raw is None or str(raw).strip().lower() in ("none", "unlimited", "inf")
    cap = 0 if unlimited else parse_int(raw, 0)
    return Limits(max_iterations=cap if cap > 0 else None, budget_warning=ratio,
                  max_retries=parse_int(config.get("agent.api_max_retries"), 3, lo=0))


def wire(message: MessageRecord) -> dict[str, Any]:
    """A stored row as the model was sent it: `api_content` where the row shows other text, and a
    reply's reasoning as it came (each wire decides what of it goes back)."""
    content = message.api_content if message.api_content is not None else message.content
    row: dict[str, Any] = {"role": message.role, "content": content}
    if message.tool_calls:
        row["tool_calls"] = list(message.tool_calls)
    if message.tool_call_id is not None:
        row["tool_call_id"] = message.tool_call_id
    if message.role == "assistant":
        if message.reasoning:
            row["reasoning"] = message.reasoning
        if message.reasoning_content is not None:
            row["reasoning_content"] = message.reasoning_content
        if message.reasoning_details:
            row["reasoning_details"] = [dict(detail) for detail in message.reasoning_details]
    return row


def record(row: Mapping[str, Any], meta: RowMeta | None = None, *, summary: bool = False) -> MessageRecord:
    """The stored form of a transcript row: what a client shows in `content`, what the model is sent
    in `api_content` when that differs (`RowMeta.shown`)."""
    usage = meta.usage if meta else None
    shown = meta.shown if meta else None
    content = row.get("content")
    details = row.get("reasoning_details")
    return MessageRecord(
        role=row["role"], content=shown if shown is not None else durable(content), timestamp=time.time(),
        tool_calls=tuple(row.get("tool_calls") or ()), tool_call_id=row.get("tool_call_id"),
        tool_name=meta.call.name if meta and meta.call else None, finish_reason=meta.finish if meta else None,
        reasoning=(meta.reasoning if meta else None) or row.get("reasoning"), uid=meta.uid if meta else None,
        token_count=usage.prompt_tokens + usage.completion_tokens if usage else None, summary=summary,
        reasoning_content=row.get("reasoning_content"),
        reasoning_details=tuple(d for d in details if isinstance(d, Mapping)) if isinstance(details, list) else (),
        api_content=content if shown is not None and isinstance(content, str) else None,
        display_kind=meta.display_kind if meta else None, display_metadata=meta.metadata if meta else None)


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
                 stored: Callable[[Mapping[str, Any], int, str, UserMessage | None], None]) -> None:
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
        self.stored(row, message_id, message.uid or "", meta.message)
