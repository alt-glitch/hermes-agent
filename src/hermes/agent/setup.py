"""What opening a session reads and pins: environment, config and route (`Setup`), then the tool
surface and the system prompt (`pin`), and the sink that stores each transcript row."""

import logging
import math
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes_plugin.memory import is_core_memory_provider

from hermes import secrets as secret_sources
from hermes.agent.conversation import codec
from hermes.agent.conversation.parts import Message, ToolResult, stub_of
from hermes.agent.delegation import backends as delegation_backends
from hermes.agent.delegation.routing import section as delegation_section
from hermes.agent.images import durable
from hermes.agent.memory import Inactive, Memory, joining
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
from hermes.core.config.views import AgentSection, CompressionSection, MemorySection, SecretsSection, SkillsSection
from hermes.core.endpoint import provider_id
from hermes.core.home import Home
from hermes.core.ids import SessionId
from hermes.core.ids import session_id as checked_session_id
from hermes.core.profiles.ownership import ProfileOwner, require_local
from hermes.core.scalars import parse_bool, parse_float, parse_int
from hermes.core.text import strip_unicode_tags
from hermes.model import (
    ApiMode,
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
    complete,
    fallback_chain,
    parse_reasoning,
    resolve,
    supported_efforts,
)
from hermes.model.routing import fallback_ready
from hermes.plugins import (
    bind_memory,
    left_out,
    mcp_servers,
    plugin_pages,
    plugin_terminals,
    profile_skill_dirs,
    skill_dirs,
)
from hermes.secrets.redaction import SecretPairs, exact_secrets
from hermes.store import MessageRecord, SessionRecord, SessionStore, StoredSession, UsageDelta, open_state, rescue
from hermes.store.sessions import open_temporary_state
from hermes.tools import (
    ConversationState,
    DelegationSchema,
    PluginTerminals,
    Provisioner,
    SurfaceContext,
    ToolContext,
    ToolSurface,
    build_surface,
    shell_hooks,
    sync_bundled_skills,
)
from hermes.tools.bots.message import with_message_agent
from hermes.tools.bots.roster import BOT_CHAT_TITLE, Roster
from hermes.tools.device.dispatch import run_on_device
from hermes.tools.exec import PolicyError
from hermes.tools.exec import policy as terminal_policy
from hermes.tools.knowledge.skills import preload
from hermes.tools.media.vision.pixels import fit as fit_pictures

if TYPE_CHECKING:
    from hermes.agent.session import SessionOptions
    from hermes.agent.titles import Source
    from hermes.plugins import Plugins
    from hermes.tools import ToolHooks, ToolSpec
    from hermes.tools.mcp import Hub
    from hermes.tools.registry.types import Guardian, Sampler

log = logging.getLogger(__name__)


@dataclass(slots=True)
class SkillLaunch:
    """A session's guidance. Rebuilding the prompt never reruns a skill."""
    pending: preload.Selection | None = None
    text: str = ""

    def render(self, ctx: ToolContext, tools: ToolSurface) -> str:
        if self.pending:
            enabled = any(name in tools.names for name in ("skills_list", "skill_view", "skill_manage"))
            self.text = self.pending.render(ctx, automatic=enabled)
            self.pending = None
        return self.text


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
    owner: ProfileOwner
    memory: Memory | None = None       # the external memory provider, where it may join (`hermes.agent.memory`)
    plugins: Plugins | None = None     # the profile's plugins (`hermes.plugins`); None when it has none
    memory_notice: str = ""            # the configured provider is unavailable: what the user is told
    providers: Catalog | None = None   # the provider table with the plugins' providers; None: the shipped one
    mcp: Hub | None = None
    skills: SkillLaunch = field(default_factory=SkillLaunch)
    state: ConversationState = field(default_factory=ConversationState, repr=False)
    launch_environ: Mapping[str, str] = field(default_factory=dict, repr=False)  # before the home's .env
    source_secrets: SecretPairs = field(default=(), repr=False)  # what a secret source set: masked in results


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


@dataclass(frozen=True, slots=True)
class Resume:
    store: SessionStore
    history: StoredSession
    owner: ProfileOwner


def setup(home: Home, environ: Mapping[str, str], options: SessionOptions, packages: Provisioner, *,
          resume: Resume | None = None, cwd: Path | None = None) -> Setup:
    # A new default home may not exist until opening the store. A named profile
    # must already be present. Pin existing homes before reading any settings.
    owner = resume.owner if resume else ProfileOwner.bind(home.path)
    if task := options.curator:
        if task.owner != owner or resume or options.child or options.ignore_user_config:
            raise ValueError("The selected curator profile changed or is unavailable.")
        task.owner.check()
    if owner.identity is None and home.profile.is_default and not home.path.exists() and not resume:
        require_local(home)
    else:
        require_local(owner)
    isolated = options.ignore_user_config or options.child is not None or task is not None
    if isolated and options.skills:
        raise preload.Unavailable("--skills cannot preload profile skills in an isolated session.")
    launch_environ, environ = environ, _with_dotenv(home, environ)
    source_secrets: SecretPairs = ()
    if options.ignore_user_config:
        config = Config(effective({}, lookup=environ.get), {})
    else:
        config = ConfigStore(home.path).load(lookup=environ.get, keep_good=True)
        environ, config, source_secrets = _with_secret_sources(home, config, environ)
    plugins = _plugins(home, environ, options)
    table = _providers(plugins)
    try:
        route, options = _session_route(home, config, options, environ, table, resume)
    except RouteError as error:
        raise _explained(home, error) from error
    state = ConversationState()
    if task:
        state.reviewed_skills = set()
        state.curator = "preview" if task.preview else "live"
    skills = SkillLaunch(text=resume.history.preloaded_skills if resume else "")
    automatic = not (options.ignore_rules or parse_bool(environ.get("HERMES_IGNORE_RULES")))
    if not resume and not isolated and cwd and (options.skills or (automatic and config.view(SkillsSection).auto_load)):
        sync_bundled_skills(home, config=config, environ=environ)
        context = ToolContext(home, cwd, environ, config, "", options.platform, state,
                              plugin_skills=skill_dirs(plugins))
        skills.pending = preload.Selection.read(context, options.skills, automatic=automatic)
    if owner.identity is None:
        owner = ProfileOwner.bind(home.mkdir())
    require_local(owner)
    state.profile_owner = owner
    store = resume.store if resume else SessionStore(open_temporary_state() if task else open_state(home.path))
    try:
        require_local(owner)
        memory, notice, options = _memory(home, options, config, plugins)
    except BaseException:
        if resume is None:
            store.db.close()
        raise
    # Only the selected provider and required checkpoint binding belong to the
    # review. Do not expose chat hooks, prompt insertions or third-party tools.
    return Setup(home, environ, config, route, store, packages, options, owner, memory,
                 None if task else plugins, memory_notice=notice, providers=table, skills=skills, state=state,
                 launch_environ=launch_environ, source_secrets=source_secrets)


def _memory(home: Home, options: SessionOptions, config: Config,
            plugins: Plugins | None) -> tuple[Memory | None, str, SessionOptions]:
    child = options.child
    fork = child is not None or options.curator is not None
    if fork and not config.view(CompressionSection).checkpoint_required:
        return None, "", options
    # Never reuse a directly injected parent provider. The selected plugin
    # creates a separate child-scoped instance for required checkpoints.
    provider = None if fork else options.memory
    name = config.view(MemorySection).provider
    gone = left_out(name)  # a provider this version leaves out: built-in memory, and the user is told
    if (not options.ignore_user_config and provider is None and (plugins or gone)
            and not is_core_memory_provider(name)):
        settings = config.get(("memory", name))
        binding = bind_memory(plugins, name, settings if isinstance(settings, dict) else {}) if plugins else None
        if binding is not None and binding.available():
            memory = Memory(binding.provider, "", options.platform, binding=binding,
                            fork_of=child.parent_id if child else "" if fork else None)
            notice = ""
        else:
            if binding is not None:
                binding.close()
            if fork:
                return None, "", options
            options = replace(options, memory=Inactive(name, gone or ""))
            _, notice = joining(options.memory, home)
            memory = None
    else:
        provider, notice = joining(provider, home)
        memory = Memory(provider, "", options.platform) if provider is not None else None
    return memory, notice, options


def _explained(home: Home, error: RouteError) -> RouteError:
    """*error* naming the unloaded previous-API plugin its provider comes from, when one does: every surface
    (one-shot, REPL, gateway, desktop and terminal UI) shows the route error, so the reason reaches them all."""
    from hermes.plugins import unloaded

    note = unloaded(home, error.provider) if error.provider else None
    return RouteError(error.problem, f"{error} ({note})", provider=error.provider) if note else error


def _providers(plugins: Plugins | None) -> Catalog | None:
    """The provider table with the plugins' providers, when a plugin declares one (manifests only)."""
    if plugins is None or not any(entry.manifest is not None and entry.manifest.providers
                                  for entry in plugins.enabled):
        return None
    from hermes.plugins.providers import catalog

    table, clashes = catalog(plugins)
    for clash in clashes:
        log.warning("a plugin's model provider %r is not offered: Hermes already reads that name as a provider",
                    clash)
    return table


def _plugins(home: Home, environ: Mapping[str, str], options: SessionOptions) -> Plugins | None:
    """The profile's plugins, read from their manifests (no plugin is imported here). A profile with no
    plugin folder costs one listdir; `--ignore-user-config` and `--safe-mode` run without plugins."""
    from hermes.plugins import has_any

    if options.ignore_user_config or not has_any(home):
        return None
    from hermes.plugins.runtime.shared import shared

    return shared(home, environ, Path.cwd())


def _with_secret_sources(home: Home, config: Config, environ: dict[str, str]) -> tuple[dict[str, str], Config,
                                                                                         SecretPairs]:
    """The enabled external secret sources (`secrets.*`: Bitwarden, 1Password) over `.env`, as `main` applies them
    at start-up; a failing source is logged and the session goes on. The config is read again when a source set
    a variable, since config.yaml may name it (`${VAR}`). Last: the applied values every tool result masks."""
    section = config.view(SecretsSection)
    if not secret_sources.any_enabled(section):
        return environ, config, ()
    applied, report = secret_sources.overlay(home.path, section, environ)
    for line in report.warnings():
        log.info("secret source: %s", line)
    exact = exact_secrets(report.in_effect(applied))
    if not report.provenance:
        return applied, config, exact
    return applied, ConfigStore(home.path).load(lookup=applied.get, keep_good=True), exact


def _with_dotenv(home: Home, base: Mapping[str, str]) -> dict[str, str]:
    """The process environment with the home's `.env` over it: the user's file beats a stale
    shell export."""
    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(base)
    except FileNotFoundError:
        dotenv = {}
    return {**base, **dotenv}


def _session_route(home: Home, config: Config, options: SessionOptions, environ: Mapping[str, str],
                   table: Catalog | None, resume: Resume | None) -> tuple[Route, SessionOptions]:
    """Resolve once from the same credential snapshot. An explicit choice overrides stored history."""
    if options.child is not None and options.child.route is not None:
        return options.child.route, options
    auth = AuthStore.at(home.path).read()
    if task := options.curator:
        request = task.request(config, _route_request(config, options))
        return task.overrides(config, resolve(request, environ, auth=auth, table=table)), options
    if resume and resume.history.model and not (options.child or options.model or options.provider):
        saved = replace(options, model=resume.history.model, provider=resume.history.provider)
        level = resume.history.reasoning
        if level and not saved.reasoning and level in supported_efforts(saved.provider or "", resume.history.model):
            saved = replace(saved, reasoning=level)
        try:
            # As on main, history follows the profile's configured destination: the user's own config.yaml
            # (or the administrator's overlay) names it, never the stored row, so a moved endpoint resumes.
            stored = resolve(_route_request(config, saved), environ, auth=auth, table=table)
        except RouteError:
            log.warning("Saved session route unavailable. Using the configured model.")
        else:
            if fallback_ready(stored) or stored.quirks.mint is not None:
                return stored, saved
            # main re-resolves a stored provider's credentials and, when there are none here, keeps the ambient
            # route "so the session still opens" (`_restore_session_model`): a home whose old chats ran on a
            # provider it has no key or login for any more resumes them on the one it is set up with.
            configured = resolve(_route_request(config, options), environ, auth=auth, table=table)
            if configured.provider == stored.provider:
                return stored, saved
            log.warning("Saved session provider %s has no credentials here. Using the configured model.",
                        stored.provider)
            return configured, options
    return resolve(_route_request(config, options), environ, auth=auth, table=table), options


def title(setup: Setup, text: str, session_id: SessionId | None = None) -> tuple[str, Source] | None:
    """`main`'s model title for *text*: one request to the `title_generation` side route, thinking
    off, no tools, its JSON schema, 512 tokens, the task's 30 s, streamed only where `main`'s side
    client streams (Messages, Responses); None when titling is switched off or the reply is not a
    title. Raises `ModelError` and `RouteError` (a host logs them: the derived title stays)."""
    return _title(setup.home, setup.config, setup.environ, setup.options, setup.providers, text, session_id)


def profile_title(home: Home, environ: Mapping[str, str], options: SessionOptions,
                  text: str) -> tuple[str, Source] | None:
    """`title` outside a session (`hermes sessions retitle-skills`): the profile's config and `.env`, *options*'
    model as the main route. Raises as `title` does."""
    env = _with_dotenv(home, environ)
    config = ConfigStore(home.path).load(lookup=env.get)
    return _title(home, config, env, options, None, text, None)


def _title(home: Home, config: Config, environ: Mapping[str, str], options: SessionOptions,
           providers: Catalog | None, text: str, session_id: SessionId | None) -> tuple[str, Source] | None:
    from hermes.agent import titles

    section = config_section(config, "auxiliary", "title_generation")
    if not parse_bool(section.get("enabled"), True) or not parse_bool(section.get("model_upgrade_enabled"), True):
        return None
    main = _route_request(config, options)
    aux = replace(auxiliary_request(config.data, "title_generation", main), reasoning=parse_reasoning("none"))
    route = resolve(aux, environ, auth=AuthStore.at(home.path).read(), table=providers)
    language = str(section.get("language") or "").strip()
    timeout = units.seconds(parse_float(section.get("timeout"), titles.TIMEOUT, lo=1.0))
    request = ChatRequest(titles.messages(text, language), (), session_id=session_id, max_tokens=titles.MAX_TOKENS,
                          timeout=timeout, response_format=titles.RESPONSE_FORMAT)
    reply = complete(route, request, environ, stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES))
    return titles.judge(reply.text, reply.reasoning or "", source=text)


GUARDIAN_MAX_TOKENS = 16      # one word: APPROVE, DENY or ESCALATE
SIDE_TIMEOUT = 30.0           # `main`'s side-task timeout when `auxiliary.<task>.timeout` is unset


def side_text(setup: Setup, task: str, system: str, user: str, *, max_tokens: int, timeout: units.Seconds) -> str:
    """One request to the `auxiliary.<task>` side route (`main`'s `call_llm(task=...)`): the system and
    user prompts, temperature 0, `auxiliary.<task>.max_tokens` else *max_tokens*, `auxiliary.<task>.timeout`
    else *timeout*; thinking off unless the task sets `reasoning_effort` or an `extra_body.reasoning`. The
    reply's text. Raises `ModelError` and `RouteError` (the caller decides what a failed side call means)."""
    section = config_section(setup.config, "auxiliary", task)
    configured = section.get("max_tokens")
    if isinstance(configured, int) and not isinstance(configured, bool) and configured > 0:
        max_tokens = configured
    aux = auxiliary_request(setup.config.data, task, _route_request(setup.config, setup.options))
    extra = section.get("extra_body")
    if section.get("reasoning_effort") in (None, "") and not (isinstance(extra, Mapping) and "reasoning" in extra):
        aux = replace(aux, reasoning=parse_reasoning("none"))
    route = resolve(aux, setup.environ, auth=AuthStore.at(setup.home.path).read(), table=setup.providers)
    request = ChatRequest(({"role": "system", "content": system}, {"role": "user", "content": user}), (),
                          max_tokens=max_tokens, temperature=0.0,
                          timeout=units.seconds(parse_float(section.get("timeout"), timeout, lo=1.0)))
    return complete(route, request, setup.environ, stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES)).text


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
        configured = section.get("provider")
        current = provider_id(configured) if configured else "auto"
        requested = provider_id(options.provider)
        if current != requested and (current != "auto" or requested.startswith("custom:")):
            # An endpoint and its credentials belong to the provider they were configured for.
            for key in ("base_url", "api_key", "default_headers", "extra_headers"):
                section.pop(key, None)
        section["provider"] = options.provider
    if options.base_url:  # main's explicit endpoint for this launch (`_explicit_base_url`)
        section["base_url"] = options.base_url
        section.pop("api_key", None)  # a configured key belongs to the configured endpoint
    if options.api_key:  # `--api-key` wins over every stored credential and is never written
        section["api_key"] = options.api_key
    agent = dict(config.get("agent") or {})
    if options.reasoning:
        section["reasoning_effort"] = options.reasoning
    return RouteRequest.from_section(section, agent, config=config.data)


def with_mcp(setup: Setup, cwd: Path, opening: ExitStack) -> Setup:
    """Keep discovery, tool calls and connections in this session's environment."""
    hub = mcp_hub(setup, cwd)
    if hub is None:
        return setup
    opening.callback(hub.close)
    return replace(setup, mcp=hub)


def mcp_hub(setup: Setup, cwd: Path) -> Hub | None:
    """The conversation's MCP servers, from *setup*'s config and its plugins; None when it names none (or it is the
    curator's)."""
    require_local(setup.owner)
    if setup.options.curator:
        return None
    plugins = mcp_servers(setup.plugins) if setup.plugins else {}
    if not plugins and not setup.config.get("mcp_servers"):
        return None
    from hermes.tools.mcp import Hub

    return Hub(setup.home, setup.environ, cwd=str(cwd), plugins=plugins)


def surface(setup: Setup, session_id: SessionId) -> ToolSurface:
    """Sync the bundled skills first: the skills index and the skill tools read the home's copy. In a Bot Chat on a
    Bot Mode install, `message_agent` follows the built surface (main injects it there, in no toolset)."""
    if setup.skills.pending is None and setup.options.curator is None:
        sync_bundled_skills(setup.home, config=setup.config, environ=setup.environ)
    options, child = setup.options, setup.options.child
    built = build_surface(SurfaceContext(
        platform=child.surface_platform if child else options.platform, model=setup.route.model,
        provider=setup.route.provider, oneshot=options.oneshot, config=setup.config, environ=setup.environ,
        enabled_toolsets=options.toolsets, disabled_toolsets=child.disabled_toolsets if child else (),
        packages=setup.packages, mcp=setup.mcp, plugin_specs=_plugin_specs(setup),
        plugin_providers=_plugin_providers(setup), delegation=_delegation(setup), terminals=_terminals(setup)))
    if options.curator:
        return options.curator.restrict(built)
    if child is None:
        if _bot_mode(setup, session_id):
            built = with_message_agent(built)
        if setup.memory is not None and memory_exposed(built, options.toolsets, _disabled(setup.config)):
            return setup.memory.with_tools(built)
        return built
    return replace(built, tools=tuple(t for t in built.tools if t["function"]["name"] not in child.dropped_tools))


def _delegation(setup: Setup) -> DelegationSchema:
    """The configured delegation backend's additions to delegate_task (`delegation.backend`; none for a curator
    review or `--ignore-user-config`, which delegate nothing on a plugin's routes)."""
    if setup.options.curator is not None or setup.options.ignore_user_config:
        return DelegationSchema()
    return delegation_backends.schema_extension(delegation_section(setup.config), setup.plugins)


def _terminals(setup: Setup) -> PluginTerminals:
    """The enabled plugins' terminal backends (`terminal.backend`), for the terminal tool and its availability."""
    return plugin_terminals(setup.plugins)


def _plugin_providers(setup: Setup) -> frozenset[str]:
    if setup.providers is None:
        return frozenset()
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
    try:
        terminal = terminal_policy(setup.config, setup.environ)
        backend, home_mode = terminal.backend, terminal.home_mode
    except PolicyError:
        backend, home_mode = "", "auto"
    return prompt_sections(setup.plugins, PromptFacts(session_id=session_id, platform=options.platform,
                                                      source=options.source, client=options.source, cwd=str(cwd),
                                                      model=setup.route.model, terminal_backend=backend,
                                                      terminal_home_mode=home_mode))


def pin(setup: Setup, session_id: SessionId, cwd: Path, started: float, now: float | None = None) -> Pinned:
    """Build the tool surface and the system prompt for a conversation started at *started*, as
    of *now* (a rebuild at a compaction; None: the start)."""
    with ThreadPoolExecutor(2) as side:
        # The toolchain probe spawns Pythons (~0.13 s); it overlaps the skills sync and the
        # surface build instead of delaying the first request.
        probe = side.submit(toolchain_line, setup.environ) if wants_toolchain(setup.config, setup.environ) else None
        version = side.submit(_code_version)
        tools = surface(setup, session_id)
        snapshot = prompt(setup, session_id, cwd, started, tools, probe.result() if probe else "", now)
        return Pinned(tools, snapshot.text, version.result(), snapshot.tier("stable") or None)


def prompt(setup: Setup, session_id: SessionId, cwd: Path, started: float, tools: ToolSurface, toolchain: str,
           now: float | None = None, *, explain_files: bool = False) -> PromptSnapshot:
    """The system prompt over *tools* as of *now* (None: the start), in its named sections."""
    options = setup.options
    skills = setup.skills
    if skills.pending:
        ctx = ToolContext(setup.home, cwd, setup.environ, setup.config, session_id, options.platform, setup.state,
                          oneshot=options.oneshot, plugin_skills=skill_dirs(setup.plugins))
        skills.render(ctx, tools)
    return build_prompt(PromptInputs(
        home=setup.home, cwd=cwd, scratch=scratch(setup.home), config=setup.config, environ=setup.environ,
        model=setup.route.model, provider=setup.route.provider, platform=options.platform,
        session_id=session_id, started=Instant(started), tool_names=frozenset(tools.names)),
        Extras(oneshot=options.oneshot, pass_session_id=options.pass_session_id, toolsets=tools.live_toolsets,
               skip_context_files=not context_files(options), explain_files=explain_files,
               load_soul=not (options.ignore_rules or options.child is not None),
               skip_memory=options.child is not None or options.curator is not None,
               toolchain=toolchain, preloaded_skills=skills.text,
               now=Instant(now) if now is not None else None,
               memory_provider=setup.memory.block() if setup.memory is not None and memory_exposed(
                   tools, options.toolsets, _disabled(setup.config)) else "",
               plugin_sections=_plugin_sections(setup, session_id, cwd), plugin_skills=skill_dirs(setup.plugins),
               bot_mode=_bot_mode(setup, session_id)))


def _bot_mode(setup: Setup, session_id: SessionId) -> str:
    """Bot Mode's teammate section, in a profile's canonical Bot Chat on a Bot Mode install (`main`'s
    `_bot_mode_parts`); "" elsewhere, and for a subagent or a curator review."""
    if setup.options.child is not None or setup.options.curator is not None or setup.options.bot_door is None:
        return ""   # without a door into teammates' Bot Chats, the tool and the section would only mislead
    row = setup.store.row(session_id)
    if row is None or (row[0] or "").strip() != BOT_CHAT_TITLE:
        return ""
    return Roster.of(setup.home).section()


def _disabled(config: Config) -> tuple[str, ...]:
    return tuple(str(name) for name in config.view(AgentSection).disabled_toolsets)


def scratch(home: Home) -> Path:
    return home.mkdir("cache", "scratch")


def skill_context(setup: Setup, session_id: SessionId, cwd: Path) -> ToolContext:
    """Recheck permission to load a queued skill, including project trust and disabled plugins."""
    if setup.options.ignore_user_config or setup.options.child is not None:
        raise ValueError("Skills cannot be invoked in an isolated session.")
    home = setup.home
    env = _with_dotenv(home, setup.environ)
    config = ConfigStore(home.path).load(lookup=env.get)
    platform = setup.options.platform
    # Adapters without their own toolset defaults use the CLI tool list. Their skill rules still
    # belong to the messaging platform that admitted the command.
    if platform == "cli" and setup.options.source not in {"cli", "oneshot"}:
        platform = setup.options.source
    plugins = profile_skill_dirs(home, config, env, cwd) if platform in {"desktop", "cli", "tui"} else ()
    return ToolContext(home, cwd, env, config, session_id, platform, setup.state, plugin_skills=plugins)


def tool_context(setup: Setup, session_id: SessionId, cwd: Path) -> ToolContext:
    """*async_delivery*: a background process's notice can reach this conversation after its turn, which
    needs a host that runs turns between the user's (not a one-shot, cron, or a delegated child: nothing
    reads their notices once the turn is over; `main`'s `declare_stateless_channel`)."""
    state = setup.state
    state.approvals.yolo = setup.options.yolo
    options = setup.options
    return ToolContext(home=setup.home, cwd=cwd, environ={**setup.environ, "TMPDIR": str(scratch(setup.home))},
                       config=setup.config, session_id=session_id, platform=options.platform,
                       surface=options.child.surface_platform if options.child else options.platform,
                       plugin_skills=skill_dirs(setup.plugins), terminals=_terminals(setup),
                       pages=plugin_pages(setup.plugins, session_id),
                       delegated_for=options.child.surface_platform if options.child else None,
                       state=state, packages=setup.packages, oneshot=options.oneshot, mcp=setup.mcp,
                       shell_hooks=None if options.curator else shell_hooks.activate(
                           setup.home, setup.config, setup.environ, cwd,
                           accept=options.accept_hooks, delegated=options.child is not None),
                       hooks=_tool_hooks(setup), guardian=guardian(setup), sampler=sampler(setup),
                       bots=options.bot_door, exact_secrets=setup.source_secrets, device_dispatch=run_on_device,
                       async_delivery=not options.oneshot and options.detached_results and options.child is None)


def _tool_hooks(setup: Setup) -> ToolHooks | None:
    if setup.plugins is None or not setup.plugins.any_hooks:
        return None
    from hermes.plugins.bindings.hooks import ToolHookBridge

    hooks = setup.plugins.hooks()
    wanted = hooks.wants("tool.before") or hooks.wants("tool.start") or hooks.wants("tool.after")
    return ToolHookBridge(hooks) if wanted else None


def tools_document(surface: ToolSurface) -> str:
    """*surface*'s tools[] pin as this build records it."""
    return surface.to_json(_code_version())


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
    if setup.options.curator:
        chain = ()
    policy = RetryPolicy.from_config(config)
    policy = RetryPolicy(max(limits.max_retries, 1), policy.recovery_cycles)
    require_local(setup.owner)
    return Caller(setup.route, setup.environ, store=AuthStore.at(setup.home.path), chain=chain, policy=policy,
                  config=config, table=setup.providers, profile_problem=setup.owner.problem, pictures=fit_pictures)


def _ratio(value: object) -> float | None:
    """`agent.budget_warning_ratio`: a finite number strictly between 0 and 1 (a quoted one too), else off."""
    try:
        ratio = float(value) if isinstance(value, int | float | str) and not isinstance(value, bool) else None
    except ValueError:
        return None
    return ratio if ratio is not None and math.isfinite(ratio) and 0 < ratio < 1 else None


def limits(config: Config, options: SessionOptions) -> Limits:
    """`agent.max_turns`; a delegated child's budget is its own (`delegation.max_iterations`)."""
    raw = config.get("agent.max_turns") if options.max_turns is None else options.max_turns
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
    stored = shown if shown is not None else durable(content)
    metadata = meta.metadata if meta else None
    tool = meta.message if meta and isinstance(meta.message, ToolResult) else None
    if tool is not None and isinstance(stored, str):
        metadata = codec.tool_parts(tool.ended, stub_of(tool), stored, tool.edits, tool.program)
    return MessageRecord(
        role=row["role"], content=stored, timestamp=time.time(),
        tool_calls=tuple(row.get("tool_calls") or ()), tool_call_id=row.get("tool_call_id"),
        tool_name=tool.name if tool else None, finish_reason=meta.finish if meta else None,
        reasoning=(meta.reasoning if meta else None) or row.get("reasoning"), uid=meta.uid if meta else None,
        token_count=usage.prompt_tokens + usage.completion_tokens if usage else None, summary=summary,
        reasoning_content=row.get("reasoning_content"),
        reasoning_details=tuple(d for d in details if isinstance(d, Mapping)) if isinstance(details, list) else (),
        api_content=content if shown is not None and isinstance(content, str) else None,
        display_kind=meta.display_kind if meta else None, display_metadata=metadata)


def _delta(usage: Usage | None) -> UsageDelta | None:
    if usage is None:
        return None
    # `main`'s input tokens leave out what the cache served or wrote (`usage_pricing.normalize_usage`).
    return UsageDelta(api_calls=1, input_tokens=usage.input_tokens, output_tokens=usage.completion_tokens,
                      cache_read_tokens=usage.cache_read_tokens, cache_write_tokens=usage.cache_write_tokens,
                      reasoning_tokens=usage.reasoning_tokens)


class Sink:
    """Stores each transcript row as it is appended, then tells *stored* its id. A new session's row
    is written with its first message, and a reply's usage with the reply: one commit (one fsync)
    per row."""

    def __init__(self, store: SessionStore, session: SessionRecord, *, created: bool,
                 stored: Callable[[Mapping[str, Any], int, str, Message | None, bool], None], rescue: Path) -> None:
        self.store, self.session, self.created, self.stored = store, session, created, stored
        self.rescue = rescue          # `<home>/sessions`: where rows go once the store was replaced
        # Its file name: an id this tree minted or `Session.resume` already checked (`ids.session_id`).
        self.rescued_as = checked_session_id(session.id)
        self.diverted = False

    def repin(self, tool_surface: str) -> None:
        """The session's tools[] pin, replaced (a rebuild a command asked for): stored now when the row exists,
        else with the first message."""
        if self.created:
            self.store.repin_tools(self.session.id, tool_surface)
        else:
            self.session = replace(self.session, tool_surface=tool_surface)

    def __call__(self, row: Mapping[str, Any], meta: RowMeta) -> None:
        if meta.uid is None:
            meta = replace(meta, uid=uuid.uuid4().hex)
        message = record(row, meta)
        if not self.diverted and self.store.db.replaced():
            self.diverted = True
            log.error("state.db was replaced under session %s; its next rows go to %s", self.session.id,
                      rescue.path(self.rescue, self.rescued_as))
        if self.diverted:  # `main`'s session rescue: written where they are found, never into a file nobody reads
            rescue.divert(self.rescue, self.rescued_as, [message])
            return
        if self.created:
            message_id = self.store.append(self.session.id, message, _delta(meta.usage))
        else:
            message_id = self.store.create(self.session, message)
            self.created = True
        withheld = "withheld_prompt" in (meta.metadata or {})
        self.stored(row, message_id, message.uid or "", meta.message, withheld)


def context_files(options: SessionOptions) -> bool:
    """Whether the conversation reads project context files (AGENTS.md, ...): into its prompt at the start, and those
    of the directories its tools reach into their results (`prompt.hints`). Not for `--ignore-rules` (and safe
    mode), a delegated child, or a conversation opened without them (`project_files`)."""
    return options.project_files and not (options.ignore_rules or options.child is not None)
