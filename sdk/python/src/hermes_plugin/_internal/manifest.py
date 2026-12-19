"""`plugin.toml`, parsed once into a frozen `Manifest`.

Everything Hermes must know before it runs a plugin's code is in the manifest: who the plugin is, which
API it was written against, what it contributes (tool schemas, command names, platform names, prompt
text) and what it needs (settings, secrets, Python packages). So Hermes can list, validate, describe and
build a conversation's `tools[]` without importing the plugin. Code is named by `Ref` ("module:attr",
relative to the plugin's directory) and imported on first use.

The parser is strict: an unknown key is a problem, so a typo is caught at `hermes plugins validate`
instead of silently doing nothing. Every problem is collected; `ManifestError.problems` lists them all.
"""

import json
import re
import string
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal, TypeIs, get_args
from urllib.parse import urlsplit

from hermes_plugin._internal.api_version import ApiVersion
from hermes_plugin._internal.backends import FAMILIES, OPTIONAL_KEYS, SINCE

MANIFEST_NAME = "plugin.toml"

_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_COMMAND = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_RPC = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")
# An HTTP route under the plugin's prefix: literal segments and `{name}` segments, as "/devices/{device_id}".
_HTTP_PATH = re.compile(r"(/([A-Za-z0-9._~-]+|\{[A-Za-z_][A-Za-z0-9_]*\}))+/?|/")
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_ENV = re.compile(r"[A-Z][A-Z0-9_]{0,127}")
_DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# An exact pin, as Hermes pins its own dependencies: name[extras]==version[; marker].
_PIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9._,-]+\])?==[A-Za-z0-9._+!-]+(\s*;\s*.+)?")

# The events a hook may name; `hermes_plugin.hooks.EVENTS` maps each to its class and rule (kept equal by a
# check there), named here so reading a manifest does not build the event classes.
HOOK_EVENTS = frozenset({
    "session.start", "session.end", "curator.end", "turn.start", "turn.end", "model.request", "model.response",
    "tool.before", "tool.after", "subagent.start", "subagent.end", "approval.request", "approval.response",
    "question.open", "question.close", "stream.start", "tool.start"})
SettingType = Literal["string", "integer", "number", "boolean", "list", "secret"]
SlotType = Literal["time", "enum", "weekdays", "text"]
SETTING_TYPES = get_args(SettingType)
TOOL_WIRES = ("chat", "anthropic", "responses")
BACKEND_KEYS = ("summary", "check", "doctor", "setup", "route_keys")


def _setting_type(value: str) -> TypeIs[SettingType]:
    return value in SETTING_TYPES


def _slot_type(value: str) -> TypeIs[SlotType]:
    return value in get_args(SlotType)


@dataclass(frozen=True, slots=True)
class Problem:
    """One thing wrong with a manifest. `where` is the key path (`tool[0].parameters`)."""

    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.where}: {self.message}" if self.where else self.message


class ManifestError(ValueError):
    """The manifest cannot be used. `problems` lists every problem found, in file order."""

    def __init__(self, problems: tuple[Problem, ...]) -> None:
        super().__init__("; ".join(str(p) for p in problems))
        self.problems = problems


@dataclass(frozen=True, slots=True)
class Ref:
    """Code in the plugin: `module` is dotted and relative to the plugin's directory, `attribute` a name in it."""

    module: str
    attribute: str

    def __str__(self) -> str:
        return f"{self.module}:{self.attribute}"


@dataclass(frozen=True, slots=True)
class Setting:
    """A setting the user may change (`hermes plugins config`); read as `plugin.settings[key]`.

    `env` names a variable whose value is used when the user set nothing. A `secret` setting is stored in
    the profile's `.env`, never in `config.yaml`, and is masked wherever it is shown."""

    key: str
    type: SettingType
    default: Any = None
    label: str = ""
    description: str = ""
    choices: tuple[Any, ...] = ()
    env: str = ""
    strict: bool = False       # (1.6) a stored value of the wrong type or outside choices is refused, not replaced
    config: str = ""           # (1.6) a read-only fallback location in config.yaml ("browser.camofox.user_id")
    env_first: bool = False    # (1.6) `env` beats the stored value

    @property
    def uses_newer_keys(self) -> bool:
        return self.strict or bool(self.config) or self.env_first

    def accepts(self, value: object) -> bool:
        """Check a proposed value against the same contract in editors and plugin code."""
        return _fits(self.type, value) and (not self.choices or value in self.choices)


@dataclass(frozen=True, slots=True)
class Secret:
    """A credential the plugin reads with `plugin.secret(name)`, kept in the profile's `.env`."""

    name: str
    description: str = ""
    url: str = ""
    required: bool = True


@dataclass(frozen=True, slots=True)
class Tool:
    """A tool the model can call. `parameters` is its JSON Schema; the handler is `(args, call) -> result`;
    `available(plugin) -> bool`, when given, decides whether a new session offers it (a short check)."""

    name: str
    description: str
    parameters: Mapping[str, Any]
    handler: Ref
    toolset: str
    emoji: str = ""
    available: Ref | None = None
    parallel_safe: bool = False
    max_result_chars: int | None = None


@dataclass(frozen=True, slots=True)
class Hook:
    """Code run at a moment of a session (`event`, one of `hermes_plugin.EVENTS`)."""

    event: str
    handler: Ref


@dataclass(frozen=True, slots=True)
class PromptSection:
    """Text added to the system prompt of new sessions: `text`, or `handler(facts, plugin) -> str` ("" adds nothing).
    The text is fixed when a session's prompt is built and kept for its life (the prompt cache)."""

    id: str
    text: str = ""
    handler: Ref | None = None


@dataclass(frozen=True, slots=True)
class Command:
    """A slash command (`/name args`) in every chat surface; the handler is `(args, ctx) -> reply text`."""

    name: str
    description: str
    handler: Ref
    args: str = ""
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CliCommand:
    """`hermes <name> ...`: `arguments(parser)` adds its flags (imported only when the command runs),
    `handler(args, ctx) -> exit code`."""

    name: str
    help: str
    handler: Ref
    description: str = ""
    arguments: Ref | None = None


@dataclass(frozen=True, slots=True)
class Platform:
    """A chat platform the gateway can serve. `factory(setup) -> Adapter`; `env` names the variables
    whose presence turns it on (the first is its token). (1.6) `enabled(plugin) -> bool` also turns it on (a
    pairing the plugin keeps itself) when config.yaml has no `enabled` for it; `home_env` names the variable of
    its home channel (default `<NAME>_HOME_CHANNEL`) and `home` is the home when nothing sets one."""

    name: str
    label: str
    factory: Ref
    env: tuple[str, ...] = ()
    enabled: Ref | None = None
    home_env: str = ""
    home: str = ""

    @property
    def uses_newer_keys(self) -> bool:
        """Whether it sets a key added in 1.6."""
        return self.enabled is not None or bool(self.home_env or self.home)


EFFORT_LEVELS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
"""(1.6) The reasoning levels a provider's `efforts` may list (`hermes model` adds "Disable reasoning" itself)."""


@dataclass(frozen=True, slots=True)
class ModelProvider:
    """A model provider: an endpoint speaking one of Hermes' wires (`wire`, `base_url`, keyed by `key_env`),
    or, from API 1.1, the plugin's own `transport(call) -> chunks` (`hermes_plugin.provider`). `aliases` maps
    a name users type to the id sent; `env` names variables a transport may pass to programs it starts;
    `sign_in` and `refresh` are its sign-in flow and token refresh (the credential is kept by Hermes).
    (1.6) `names`: other spellings of the provider's id, read wherever Hermes reads a provider name
    (`model.provider`, `hermes auth`); `status` and `sign_out` word `hermes auth status|logout|disconnect`;
    `keys`: the API key variables, first wins (in place of `key_env`, and for a transport too: Hermes then picks
    the key as for a built-in, a `hermes auth add` row or the first variable set, and hands it to the transport
    as `call.credential`, kind `api_key`); `check_key`: the setup's check of a key the person gives; a transport
    may declare the endpoint it reaches (`base_url`, with `base_url_env` the variable that moves it): keys stored
    for it are bound to it and the transport gets it as `call.base_url`; `account`: the credential field naming the
    account it signed in to (a field of `Credential.extra`): a new sign-in to the same account replaces the
    profile's own rows for it instead of adding one (main's google plugin replaced by `google_sub`); `efforts`:
    the reasoning levels `hermes model` offers per model id (`{"<model>" = [levels]}`; an empty list skips the
    step; a model not listed gets Hermes' whole ladder), main's `setup_reasoning_efforts`."""

    id: str
    label: str
    wire: str = ""
    base_url: str = ""
    key_env: str = ""
    models: tuple[str, ...] = ()
    default_model: str = ""
    transport: Ref | None = None
    aliases: Mapping[str, str] = field(default_factory=dict)
    aux_model: str = ""
    context_window: int | None = None
    env: tuple[str, ...] = ()
    sign_in: Ref | None = None
    refresh: Ref | None = None
    prepare_messages: Ref | None = None
    names: tuple[str, ...] = ()
    status: Ref | None = None
    sign_out: Ref | None = None
    keys: tuple[str, ...] = ()
    check_key: Ref | None = None
    base_url_env: str = ""
    account: str = ""
    efforts: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def uses_newer_keys(self) -> bool:
        """Whether it sets a key added in 1.6."""
        return bool(self.names or self.keys or self.base_url_env or self.account or self.efforts) or any(
            ref is not None for ref in (self.status, self.sign_out, self.check_key))

    @property
    def key_variables(self) -> tuple[str, ...]:
        """The variables its API key is read from, first wins (`keys`, else `key_env`)."""
        return self.keys or ((self.key_env,) if self.key_env else ())


@dataclass(frozen=True, slots=True)
class Backend:
    """A provider of one of Hermes' service families (`web_search`, `image`, `speech`, `memory`; from 1.6
    `terminal`, `delegation`, `browser_page`), chosen by name in the family's config key; `factory` builds the
    object implementing the family's protocol (`factory(plugin)`; a terminal's `factory(setup, plugin)`).

    (1.6) What Hermes shows and checks without building one: `summary` (one line for pickers), `check(plugin) ->
    str | None` (why it cannot run here, a short check), `doctor(plugin) -> rows` (`hermes doctor`), `setup` (lines
    `hermes setup` prints after the pick), `route_keys` (a delegation backend's own route-entry keys editors may
    write)."""

    family: str
    name: str
    label: str
    factory: Ref
    summary: str = ""
    check: Ref | None = None
    doctor: Ref | None = None
    setup: tuple[str, ...] = ()
    route_keys: tuple[str, ...] = ()

    @property
    def uses_newer_keys(self) -> bool:
        """Whether it sets a key added in 1.6."""
        return bool(self.summary or self.check or self.doctor or self.setup or self.route_keys)


@dataclass(frozen=True, slots=True)
class McpServer:
    """An MCP server the plugin ships or names: `command` + `args` (stdio, run in the plugin directory) or
    `url` (Streamable HTTP). `env` names the secrets passed to it. Its tools join like any MCP server's."""

    name: str
    command: str = ""
    args: tuple[str, ...] = ()
    url: str = ""
    env: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Rpc:
    """A method clients call as `plugin.call {plugin: <id>, method, params}`; `handler(params, call) -> result`."""

    method: str
    handler: Ref


@dataclass(frozen=True, slots=True)
class Http:
    """(API 1.5) An HTTP route on the gateway's listener at `/api/plugins/<id><path>`, where the dashboard
    served a plugin's REST routes in `main`. `{name}` in *path* matches one segment and reaches the handler
    in `HttpRequest.params`; `handler(request) -> HttpResponse | JSON value`."""

    method: str
    path: str
    handler: Ref

    @property
    def route(self) -> str:
        """What two rows may not share: the method and the path with its segment names left out."""
        return f"{self.method} {re.sub(r'\{[^}]*\}', '{}', self.path.rstrip('/') or '/')}"


@dataclass(frozen=True, slots=True)
class SessionEnv:
    """Variables set in every command the agent runs: `handler(session_id, plugin) -> {name: value | None}`
    for the names in `names` (None unsets)."""

    names: tuple[str, ...]
    handler: Ref


@dataclass(frozen=True, slots=True)
class Task:
    """A side task with its own model, configured under `auxiliary.<name>` like Hermes' own. (1.6) `inherit` names
    one of Hermes' own side tasks (`HERMES_TASKS`): where `auxiliary.<name>` sets no timeout or temperature, that
    task's are used (`auxiliary.vision.temperature` for a browser's screenshot task). The route itself is never
    inherited: an unset route follows the conversation's model, as for any plugin task."""

    name: str
    label: str
    description: str = ""
    inherit: str = ""


HERMES_TASKS = ("vision", "compression", "approval", "mcp", "title_generation", "review", "memory_query_rewrite",
                "tts_audio_tags", "voice_chat", "triage_specifier", "kanban_decomposer", "profile_describer",
                "curator", "group_router")
"""(1.6) Hermes' own side tasks (`auxiliary.<name>`), which a plugin's `[[task]]` may `inherit`."""


@dataclass(frozen=True, slots=True)
class Page:
    """A page in the dashboard or the desktop app: `entry` is an ES module in the plugin directory that
    the app loads and hands its plugin API."""

    surface: str
    entry: str
    label: str
    icon: str = ""


@dataclass(frozen=True, slots=True)
class BlueprintSlot:
    """One field of an automation's setup form."""
    name: str
    type: SlotType
    label: str
    default: str | None = None
    options: tuple[str, ...] = ()
    optional: bool = False
    strict: bool = True
    help: str = ""


@dataclass(frozen=True, slots=True)
class Blueprint:
    """A parameterized job. The host supplies the owning plugin's namespace."""
    key: str
    title: str
    description: str
    schedule_template: str
    prompt_template: str
    slots: tuple[BlueprintSlot, ...] = ()
    category: str = "general"
    deliver_default: str = "origin"
    skills: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        fields = {slot.name: slot for slot in self.slots}
        if len(fields) != len(self.slots):
            raise ValueError("slot names must be unique")
        derived = {"dow": None, "hour": "time", "minute": "time"}
        for template in ("prompt_template", "schedule_template"):
            for _, name, spec, conversion in string.Formatter().parse(getattr(self, template)):
                if name is None:
                    continue
                if spec or conversion or not _IDENT.fullmatch(name):
                    raise ValueError(f"{template} must use plain slot names in braces")
                key = derived.get(name, name) if template == "schedule_template" else name
                if key is not None:
                    if key not in fields:
                        raise ValueError(f"{template} needs a slot named {key!r}")
                    if fields[key].optional and not fields[key].default:
                        raise ValueError(f"{template} uses optional slot {key!r} without a default")


@dataclass(frozen=True, slots=True)
class Manifest:
    """One plugin, as its `plugin.toml` declares it."""

    id: str
    name: str
    version: str
    api: ApiVersion
    description: str = ""
    author: str = ""
    license: str = ""
    homepage: str = ""
    tags: tuple[str, ...] = ()
    setup: Ref | None = None
    python: tuple[str, ...] = ()
    auth: tuple[str, ...] = ()  # API 1.1: names of sign-in state kept in Hermes' credential store
    secrets: tuple[Secret, ...] = ()
    settings: tuple[Setting, ...] = ()
    tools: tuple[Tool, ...] = ()
    hooks: tuple[Hook, ...] = ()
    prompts: tuple[PromptSection, ...] = ()
    commands: tuple[Command, ...] = ()
    cli: tuple[CliCommand, ...] = ()
    platforms: tuple[Platform, ...] = ()
    providers: tuple[ModelProvider, ...] = ()
    backends: tuple[Backend, ...] = ()
    mcp: tuple[McpServer, ...] = ()
    rpc: tuple[Rpc, ...] = ()
    http: tuple[Http, ...] = ()  # API 1.5
    events: tuple[str, ...] = ()
    env: tuple[SessionEnv, ...] = ()
    tasks: tuple[Task, ...] = ()
    pages: tuple[Page, ...] = ()
    blueprints: tuple[Blueprint, ...] = ()
    skills: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def refs(self) -> tuple[tuple[str, Ref], ...]:
        """Every piece of code the manifest names, with where it is named (for `validate`)."""
        found: list[tuple[str, Ref]] = []
        if self.setup:
            found.append(("plugin.setup", self.setup))
        for kind, items in (("tool", self.tools), ("hook", self.hooks), ("prompt", self.prompts),
                            ("command", self.commands), ("cli", self.cli), ("platform", self.platforms),
                            ("provider", self.providers), ("backend", self.backends), ("rpc", self.rpc),
                            ("http", self.http), ("env", self.env)):
            for i, item in enumerate(items):
                for attr in ("handler", "factory", "available", "arguments", "transport", "sign_in", "refresh",
                             "prepare_messages", "check", "doctor"):
                    ref = getattr(item, attr, None)
                    if isinstance(ref, Ref):
                        found.append((f"{kind}[{i}].{attr}", ref))
        return tuple(found)

    def contributions(self) -> dict[str, int]:
        """How many of each kind it contributes, for listings (kinds with none left out)."""
        counts = {"tools": len(self.tools), "hooks": len(self.hooks), "prompt sections": len(self.prompts),
                  "commands": len(self.commands), "cli commands": len(self.cli), "platforms": len(self.platforms),
                  "model providers": len(self.providers), "backends": len(self.backends),
                  "mcp servers": len(self.mcp), "session env": len(self.env),
                  "rpc methods": len(self.rpc), "http routes": len(self.http), "pages": len(self.pages),
                  "tasks": len(self.tasks),
                  "blueprints": len(self.blueprints), "skills": 1 if self.skills else 0}
        return {kind: n for kind, n in counts.items() if n}


def load(directory: Path) -> Manifest:
    """Read and parse `<directory>/plugin.toml`. Raises `ManifestError` (also for a missing or unreadable
    file, or TOML that does not parse)."""
    path = directory / MANIFEST_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ManifestError((Problem("", f"no {MANIFEST_NAME} in {directory}"),)) from None
    except (OSError, UnicodeDecodeError) as error:
        raise ManifestError((Problem("", f"cannot read {path}: {error}"),)) from None
    return parse(text, root=directory)


def parse(text: str, *, root: Path | None = None) -> Manifest:
    """Parse manifest text. *root* is the plugin directory, for files the manifest names (a tool's
    `parameters = "schemas/x.json"`). Raises `ManifestError` listing every problem."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ManifestError((Problem("", f"not valid TOML: {error}"),)) from None
    return parse_mapping(data, root=root)


def parse_mapping(data: Mapping[str, Any], *, root: Path | None = None) -> Manifest:
    """Parse an already-decoded manifest (what `parse` does after TOML)."""
    reader = _Reader(root)
    manifest = reader.manifest(data)
    if reader.problems or manifest is None:
        raise ManifestError(tuple(reader.problems))
    return manifest


_UNSET = Ref("", "")


class _Table:
    """One TOML table being read: hands out keys and reports, at `close`, every key nobody asked for."""

    def __init__(self, reader: _Reader, where: str, data: Mapping[str, Any]) -> None:
        self.reader, self.where, self.data, self.used = reader, where, data, set[str]()

    def _at(self, key: str) -> str:
        return f"{self.where}.{key}" if self.where else key

    def _get(self, key: str, kinds: tuple[type, ...], what: str, required: bool) -> Any:
        self.used.add(key)
        if key not in self.data:
            if required:
                self.reader.problem(self._at(key), "is required")
            return None
        value = self.data[key]
        if not isinstance(value, kinds) or (bool not in kinds and isinstance(value, bool)):
            self.reader.problem(self._at(key), f"must be {what}")
            return None
        return value

    def text(self, key: str, *, required: bool = False, pattern: re.Pattern[str] | None = None,
             rule: str = "") -> str:
        value = self._get(key, (str,), "a string", required)
        if value is None:
            return ""
        if pattern is not None and not pattern.fullmatch(value):
            self.reader.problem(self._at(key), f"{value!r} is not valid ({rule})")
            return ""
        if required and not value.strip():
            self.reader.problem(self._at(key), "must not be empty")
        return value

    def flag(self, key: str) -> bool:
        return bool(self._get(key, (bool,), "true or false", False))

    def integer(self, key: str) -> int | None:
        value = self._get(key, (int,), "an integer", False)
        if value is not None and value <= 0:
            self.reader.problem(self._at(key), "must be positive")
            return None
        return value

    def texts(self, key: str, *, pattern: re.Pattern[str] | None = None, rule: str = "") -> tuple[str, ...]:
        value = self._get(key, (list,), "a list of strings", False) or []
        out = []
        for i, item in enumerate(value):
            if not isinstance(item, str) or (pattern is not None and not pattern.fullmatch(item)):
                self.reader.problem(f"{self._at(key)}[{i}]", f"{item!r} is not valid ({rule or 'a string'})")
            else:
                out.append(item)
        return tuple(out)

    def ref(self, key: str, *, required: bool = False) -> Ref | None:
        raw = self.text(key, required=required)
        if not raw:
            return None
        module, sep, attribute = raw.partition(":")
        if not sep or not _DOTTED.fullmatch(module) or not _IDENT.fullmatch(attribute):
            self.reader.problem(self._at(key), f"{raw!r} must name code as 'module:attribute' (module relative to "
                                               "the plugin directory, e.g. 'tools:greet')")
            return None
        return Ref(module, attribute)

    def handler(self, key: str) -> Ref:
        """A required ref. When it is missing or malformed the problem is recorded, so the manifest is never
        built and the placeholder returned here is never seen."""
        return self.ref(key, required=True) or _UNSET

    def table(self, key: str) -> Mapping[str, Any] | None:
        return self._get(key, (dict,), "a table", False)

    def array(self, key: str) -> list[tuple[str, Mapping[str, Any]]]:
        """An array of tables (`[[key]]`), each with its key path."""
        value = self._get(key, (list,), f"an array of tables ([[{key}]])", False) or []
        out = []
        for i, item in enumerate(value):
            if isinstance(item, dict):
                out.append((f"{key}[{i}]", item))
            else:
                self.reader.problem(f"{key}[{i}]", "must be a table")
        return out

    def close(self) -> None:
        for key in self.data:
            if key not in self.used:
                self.reader.problem(self._at(key), "is not a key this manifest format knows")


def _preparation_endpoint(url: str) -> bool:
    """The call must have an explicit destination. Only loopback permits cleartext."""
    try:
        parts = urlsplit(url)
        return (bool(parts.hostname) and parts.port != 0 and parts.username is None
                and not parts.fragment and "\\" not in url
                and (parts.scheme == "https" or (
                    parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost"))))
    except ValueError:
        return False


class _Reader:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root
        self.problems: list[Problem] = []

    def problem(self, where: str, message: str) -> None:
        self.problems.append(Problem(where, message))

    def each(self, top: _Table, key: str, read: Callable[[_Table], Any]) -> tuple[Any, ...]:
        out = []
        for where, data in top.array(key):
            table = _Table(self, where, data)
            item = read(table)
            table.close()
            if item is not None:
                out.append(item)
        return tuple(out)

    def manifest(self, data: Mapping[str, Any]) -> Manifest | None:
        top = _Table(self, "", data)
        head = top.table("plugin")
        if head is None:
            self.problem("plugin", "a [plugin] table with id, name, version and api is required")
            top.close()
            return None
        plugin = _Table(self, "plugin", head)
        ident = plugin.text("id", required=True, pattern=_ID, rule="lowercase letters, digits, '-' and '_'")
        api = self.api(plugin)
        fields: dict[str, Any] = dict(
            id=ident, name=plugin.text("name", required=True), version=plugin.text("version", required=True),
            description=plugin.text("description"), author=plugin.text("author"), license=plugin.text("license"),
            homepage=plugin.text("homepage"), tags=plugin.texts("tags"), setup=plugin.ref("setup"),
            python=plugin.texts("python", pattern=_PIN, rule="an exact pin such as 'httpx==0.28.1'"),
            auth=plugin.texts("auth", pattern=_ID, rule="lowercase letters, digits, '-' and '_'"),
            secrets=self.secrets(plugin), skills=self.relative(plugin, "skills"))
        plugin.close()
        fields.update(
            settings=self.settings(top), tools=self.each(top, "tool", lambda t: self.tool(t, ident)),
            hooks=self.each(top, "hook", self.hook), prompts=self.each(top, "prompt", self.prompt),
            commands=self.each(top, "command", self.command), cli=self.each(top, "cli", self.cli),
            platforms=self.each(top, "platform", self.platform), providers=self.each(top, "provider", self.provider),
            backends=self.each(top, "backend", self.backend), mcp=self.each(top, "mcp", self.mcp),
            rpc=self.each(top, "rpc", self.rpc), http=self.each(top, "http", self.http),
            events=top.texts("events", pattern=_RPC, rule="dotted lowercase names such as 'charts.authored'"),
            env=self.each(top, "env", self.env), tasks=self.each(top, "task", self.task),
            pages=self.each(top, "page", self.page), blueprints=self.each(top, "blueprint", self.blueprint))
        top.close()
        self.duplicates(fields)
        if api is not None and api < ApiVersion(1, 2):
            for index, provider in enumerate(fields["providers"]):
                if provider.prepare_messages:
                    self.problem(f"provider[{index}].prepare_messages", 'requires api = "1.2" or later')
        if api is not None and api < ApiVersion(1, 3):
            for index, hook in enumerate(fields["hooks"]):
                if hook.event == "curator.end":
                    self.problem(f"hook[{index}].event", 'requires api = "1.3" or later')
        if api is not None and api < ApiVersion(1, 6):
            for index, hook in enumerate(fields["hooks"]):
                if hook.event in ("question.open", "question.close", "stream.start", "tool.start"):
                    self.problem(f"hook[{index}].event", 'requires api = "1.6" or later')
        if api is not None and api < ApiVersion(1, 5) and fields["http"]:
            self.problem("http", 'requires api = "1.5" or later')
        if api is not None:
            self.newer(api, fields["settings"], fields["backends"], fields["tasks"], fields["platforms"],
                       fields["providers"])
        if api is None or self.problems:
            return None
        return Manifest(api=api, raw=data, **fields)

    def newer(self, api: ApiVersion, settings: tuple[Setting, ...], backends: tuple[Backend, ...],
              tasks: tuple[Task, ...], platforms: tuple[Platform, ...],
              providers: tuple[ModelProvider, ...] = ()) -> None:
        """What a manifest uses from a later API than it declares (1.6 on)."""
        for index, provider in enumerate(providers):
            if api < ApiVersion(1, 6) and provider.uses_newer_keys:
                self.problem(f"provider[{index}]", 'names, keys, base_url_env, account, efforts, status, sign_out and '
                                                   'check_key require api = "1.6" or later')
        for index, platform in enumerate(platforms):
            if api < ApiVersion(1, 6) and platform.uses_newer_keys:
                self.problem(f"platform[{index}]", 'enabled, home_env and home require api = "1.6" or later')
        for index, task in enumerate(tasks):
            if api < ApiVersion(1, 6) and task.inherit:
                self.problem(f"task[{index}].inherit", 'requires api = "1.6" or later')
        for setting in settings:
            if api < ApiVersion(1, 6) and setting.uses_newer_keys:
                self.problem(f"settings.{setting.key}", 'strict, config and env_first require api = "1.6" or later')
        for index, backend in enumerate(backends):
            if (since := SINCE.get(backend.family)) is not None and api < since:
                self.problem(f"backend[{index}].family", f'{backend.family!r} requires api = "{since}" or later')
            elif api < ApiVersion(1, 6) and backend.uses_newer_keys:
                self.problem(f"backend[{index}]", f'{", ".join(BACKEND_KEYS)} require api = "1.6" or later')

    def api(self, plugin: _Table) -> ApiVersion | None:
        plugin.used.add("api")
        raw = plugin.data.get("api")
        if raw is None:
            self.problem("plugin.api", "is required: the plugin API version the plugin is written against (api = 1)")
            return None
        try:
            return ApiVersion.parse(raw)
        except ValueError as error:
            self.problem("plugin.api", str(error))
            return None

    def relative(self, table: _Table, key: str) -> str:
        """A path inside the plugin directory: relative, no `..`."""
        raw = table.text(key)
        if raw and (PurePosixPath(raw).is_absolute() or ".." in PurePosixPath(raw).parts or "\\" in raw):
            self.problem(table._at(key), f"{raw!r} must be a relative path inside the plugin directory")
            return ""
        return raw

    def secrets(self, plugin: _Table) -> tuple[Secret, ...]:
        out = []
        for i, item in enumerate(plugin._get("secrets", (list,), "a list", False) or []):
            where = f"plugin.secrets[{i}]"
            if isinstance(item, str):
                item = {"name": item}
            if not isinstance(item, dict):
                self.problem(where, "must be a variable name or a table with name")
                continue
            t = _Table(self, where, item)
            name = t.text("name", required=True, pattern=_ENV, rule="an UPPER_CASE variable name")
            secret = Secret(name, t.text("description"), t.text("url"), t.data.get("required", True) is not False)
            t.used.add("required")
            t.close()
            if name:
                out.append(secret)
        return tuple(out)

    def settings(self, top: _Table) -> tuple[Setting, ...]:
        out = []
        for key, raw in (top.table("settings") or {}).items():
            where = f"settings.{key}"
            if not _IDENT.fullmatch(key) or not isinstance(raw, dict):
                self.problem(where, "must be a table named by a plain key (letters, digits, '_')")
                continue
            t = _Table(self, where, raw)
            kind = t.text("type", required=True)
            t.used.add("default")
            default = raw.get("default")
            choices = tuple(t._get("choices", (list,), "a list", False) or ())
            label, description = t.text("label"), t.text("description")
            env = t.text("env", pattern=_ENV, rule="an UPPER_CASE variable name")
            strict, env_first = t.flag("strict"), t.flag("env_first")
            config = t.text("config", pattern=_DOTTED, rule="a dotted config.yaml path such as 'browser.headed'")
            if config.split(".")[0] == "plugins":
                self.problem(f"{where}.config", "may not name another plugin's settings (plugins.*)")
                config = ""
            if env_first and not env:
                self.problem(f"{where}.env_first", "needs env, the variable that comes first")
            if _setting_type(kind):
                if default is not None and not _fits(kind, default):
                    self.problem(f"{where}.default", f"{default!r} is not a {kind}")
                if kind == "secret" and (strict or config or env_first):
                    self.problem(where, "a secret setting takes no strict, config or env_first")
                out.append(Setting(key, kind, default, label, description, choices, env, strict, config, env_first))
            elif kind:
                self.problem(f"{where}.type", f"{kind!r} is not one of {', '.join(SETTING_TYPES)}")
            t.close()
        return tuple(out)

    def tool(self, t: _Table, plugin_id: str) -> Tool | None:
        name = t.text("name", required=True, pattern=_TOOL_NAME, rule="letters, digits, '_' and '-', at most 64")
        parameters = self.parameters(t)
        if parameters is None:
            self.problem(f"{t.where}.parameters", "is required: the JSON Schema of the arguments (type = \"object\")")
        elif parameters.get("type") != "object":
            self.problem(f"{t.where}.parameters.type", "must be \"object\"")
        toolset = t.text("toolset", pattern=_ID, rule="lowercase letters, digits, '-' and '_'") or plugin_id
        tool = Tool(name, t.text("description", required=True), parameters or {}, t.handler("handler"),
                    toolset, t.text("emoji"), t.ref("available"), t.flag("parallel_safe"),
                    t.integer("max_result_chars"))
        return tool if name and tool.handler and parameters else None

    def parameters(self, t: _Table) -> Mapping[str, Any] | None:
        """A tool's JSON Schema: a TOML table, or the path of a JSON file in the plugin (for large schemas)."""
        raw = t.data.get("parameters")
        if not isinstance(raw, str):
            return t.table("parameters")
        relative = self.relative(t, "parameters")
        if not relative:
            return None
        if self.root is None:
            self.problem(f"{t.where}.parameters", "a schema file is read from the plugin directory; load the "
                                                  "manifest with load_manifest(directory)")
            return None
        path = (self.root / relative).resolve()
        try:
            if not path.is_relative_to(self.root.resolve()):
                raise ValueError("it is outside the plugin directory")
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            self.problem(f"{t.where}.parameters", f"cannot read {relative}: {error}")
            return None
        if not isinstance(value, dict):
            self.problem(f"{t.where}.parameters", f"{relative} must hold a JSON object")
            return None
        return value

    def hook(self, t: _Table) -> Hook | None:
        event = t.text("event", required=True)
        if event and event not in HOOK_EVENTS:
            self.problem(f"{t.where}.event",
                         f"{event!r} is not an event Hermes fires ({', '.join(sorted(HOOK_EVENTS))})")
            event = ""
        handler = t.handler("handler")
        return Hook(event, handler) if event and handler else None

    def prompt(self, t: _Table) -> PromptSection | None:
        ident = t.text("id", required=True, pattern=_ID, rule="lowercase letters, digits, '-' and '_'")
        text, handler = t.text("text"), t.ref("handler")
        if bool(text) == bool(handler):
            self.problem(t.where, "needs exactly one of text or handler")
            return None
        return PromptSection(ident, text, handler) if ident else None

    def command(self, t: _Table) -> Command | None:
        rule = "lowercase letters, digits, '-' and '_', at most 32"
        name = t.text("name", required=True, pattern=_COMMAND, rule=rule)
        command = Command(name, t.text("description", required=True), t.handler("handler"),
                          t.text("args"), t.texts("aliases", pattern=_COMMAND, rule=rule))
        return command if name and command.handler else None

    def cli(self, t: _Table) -> CliCommand | None:
        name = t.text("name", required=True, pattern=_COMMAND, rule="lowercase letters, digits, '-' and '_'")
        command = CliCommand(name, t.text("help", required=True), t.handler("handler"),
                             t.text("description"), t.ref("arguments"))
        return command if name and command.handler else None

    def platform(self, t: _Table) -> Platform | None:
        name = t.text("name", required=True, pattern=_ID, rule="lowercase letters, digits, '-' and '_'")
        platform = Platform(name, t.text("label", required=True), t.handler("factory"),
                            t.texts("env", pattern=_ENV, rule="an UPPER_CASE variable name"), t.ref("enabled"),
                            t.text("home_env", pattern=_ENV, rule="an UPPER_CASE variable name"), t.text("home"))
        return platform if name and platform.factory else None

    def provider(self, t: _Table) -> ModelProvider | None:
        ident = t.text("id", required=True, pattern=_ID, rule="lowercase letters, digits, '-' and '_'")
        transport = t.ref("transport")
        wire = t.text("wire", required=transport is None)
        if wire and wire not in TOOL_WIRES:
            self.problem(f"{t.where}.wire", f"{wire!r} is not one of {', '.join(TOOL_WIRES)}")
        if transport is not None and wire:
            self.problem(t.where, "names both a wire and a transport: a provider is one or the other")
        prepare = t.ref("prepare_messages")
        if prepare and (transport is not None or wire != "chat"):
            self.problem(f"{t.where}.prepare_messages", 'requires wire = "chat"')
        base_url = t.text("base_url", required=transport is None)
        if prepare and not _preparation_endpoint(base_url):
            self.problem(f"{t.where}.prepare_messages", "requires an HTTPS or loopback endpoint without userinfo")
        if base_url and not base_url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            self.problem(f"{t.where}.base_url", "must be https:// (or http:// on this machine)")
        aliases: dict[str, str] = {}
        for name, target in (t.table("aliases") or {}).items():
            if isinstance(target, str) and target:
                aliases[str(name)] = target
            else:
                self.problem(f"{t.where}.aliases.{name}", "must be the model id it stands for (a string)")
        window = t.integer("context_window")
        if window is not None and window < 1:
            self.problem(f"{t.where}.context_window", "must be a positive number of tokens")
        efforts: dict[str, tuple[str, ...]] = {}
        for model, levels in (t.table("efforts") or {}).items():
            if isinstance(levels, list) and all(isinstance(level, str) and level in EFFORT_LEVELS for level in levels):
                efforts[str(model)] = tuple(levels)
            else:
                self.problem(f"{t.where}.efforts.{model}", f"must be a list of levels from {', '.join(EFFORT_LEVELS)}")
        return ModelProvider(ident, t.text("label", required=True), wire, base_url,
                             t.text("key_env", pattern=_ENV, rule="an UPPER_CASE variable name"), t.texts("models"),
                             t.text("default_model"), transport, aliases, t.text("aux_model"), window,
                             t.texts("env", pattern=_ENV, rule="an UPPER_CASE variable name"), t.ref("sign_in"),
                             t.ref("refresh"), prepare,
                             t.texts("names", pattern=_ID, rule="lowercase letters, digits, '-' and '_'"),
                             t.ref("status"), t.ref("sign_out"),
                             t.texts("keys", pattern=_ENV, rule="an UPPER_CASE variable name"),
                             t.ref("check_key"),
                             t.text("base_url_env", pattern=_ENV,
                                    rule="an UPPER_CASE variable name"),
                             t.text("account", pattern=_IDENT, rule="a plain field name"), efforts) if ident else None

    def backend(self, t: _Table) -> Backend | None:
        family = t.text("family", required=True)
        if family and family not in FAMILIES:
            self.problem(f"{t.where}.family", f"{family!r} is not one of {', '.join(FAMILIES)}")
            family = ""
        name = t.text("name", required=True, pattern=_ID, rule="lowercase letters, digits, '-' and '_'")
        allowed = OPTIONAL_KEYS.get(family, frozenset())
        for key in BACKEND_KEYS:
            if key in t.data and family and key not in allowed:
                self.problem(f"{t.where}.{key}", f"is not read for a {family} backend")
        backend = Backend(family, name, t.text("label", required=True), t.handler("factory"),
                          t.text("summary"), t.ref("check"), t.ref("doctor"), t.texts("setup"),
                          t.texts("route_keys", pattern=_IDENT, rule="a plain key name"))
        return backend if family and name and backend.factory else None

    def mcp(self, t: _Table) -> McpServer | None:
        name = t.text("name", required=True, pattern=_ID, rule="lowercase letters, digits, '-' and '_'")
        command, url = t.text("command"), t.text("url")
        if bool(command) == bool(url):
            self.problem(t.where, "needs exactly one of command (stdio) or url (HTTP)")
            return None
        if url and not url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            self.problem(f"{t.where}.url", "must be https:// (or http:// on this machine)")
            return None
        server = McpServer(name, command, t.texts("args"), url,
                           t.texts("env", pattern=_ENV, rule="an UPPER_CASE variable name"))
        return server if name else None

    def rpc(self, t: _Table) -> Rpc | None:
        method = t.text("method", required=True, pattern=_RPC, rule="dotted lowercase names such as 'viewer.set'")
        handler = t.handler("handler")
        return Rpc(method, handler) if method and handler else None

    def http(self, t: _Table) -> Http | None:
        method = t.text("method", required=True).upper()
        if method and method not in HTTP_METHODS:
            self.problem(f"{t.where}.method", f"must be one of {', '.join(HTTP_METHODS)}")
            method = ""
        path = t.text("path", required=True, pattern=_HTTP_PATH,
                      rule="a path such as '/devices/{device_id}/pending' ({name} matches one segment)")
        handler = t.handler("handler")
        return Http(method, path, handler) if method and path and handler else None

    def env(self, t: _Table) -> SessionEnv | None:
        names = t.texts("names", pattern=_ENV, rule="an UPPER_CASE variable name")
        handler = t.handler("handler")
        if not names:
            self.problem(f"{t.where}.names", "must list the variables the handler may set")
        return SessionEnv(names, handler) if names and handler else None

    def task(self, t: _Table) -> Task | None:
        name = t.text("name", required=True, pattern=_IDENT, rule="letters, digits and '_'")
        inherit = t.text("inherit")
        if inherit and inherit not in HERMES_TASKS:
            self.problem(f"{t.where}.inherit", f"must be one of Hermes' side tasks: {', '.join(HERMES_TASKS)}")
            inherit = ""
        return Task(name, t.text("label", required=True), t.text("description"), inherit) if name else None

    def page(self, t: _Table) -> Page | None:
        surface = t.text("surface", required=True)
        if surface and surface not in ("dashboard", "desktop"):
            self.problem(f"{t.where}.surface", "must be \"dashboard\" or \"desktop\"")
            surface = ""
        entry = self.relative(t, "entry")
        if not entry:
            self.problem(f"{t.where}.entry", "is required: the page's ES module, relative to the plugin directory")
        page = Page(surface, entry, t.text("label", required=True), t.text("icon"))
        return page if surface and entry else None

    def blueprint_slot(self, t: _Table) -> BlueprintSlot | None:
        name = t.text("name", required=True, pattern=_IDENT, rule="a plain field name")
        kind = t.text("type", required=True)
        default = t.text("default") or None
        strict = t.flag("strict") if "strict" in t.data else True
        options = t.texts("options")
        if strict and options and default and default not in options:
            self.problem(f"{t.where}.default", "must be one of the field options")
        label, optional, help_text = t.text("label", required=True), t.flag("optional"), t.text("help")
        if not _slot_type(kind):
            self.problem(f"{t.where}.type", "must be time, enum, weekdays or text")
            return None
        return BlueprintSlot(name, kind, label, default, options, optional, strict, help_text)

    def blueprint(self, t: _Table) -> Blueprint | None:
        try:
            return Blueprint(
                key=t.text("key", required=True, pattern=_ID, rule="lowercase letters, digits, '-' and '_'"),
                title=t.text("title", required=True), description=t.text("description", required=True),
                schedule_template=t.text("schedule_template", required=True),
                prompt_template=t.text("prompt_template", required=True),
                slots=self.each(t, "slots", self.blueprint_slot), category=t.text("category") or "general",
                deliver_default=t.text("deliver_default") or "origin", skills=t.texts("skills"), tags=t.texts("tags"))
        except ValueError as error:
            self.problem(t.where, str(error))
            return None

    def duplicates(self, fields: Mapping[str, Any]) -> None:
        for kind, key in (("tools", "name"), ("commands", "name"), ("cli", "name"), ("platforms", "name"),
                          ("mcp", "name"), ("providers", "id"), ("rpc", "method"), ("http", "route"),
                          ("prompts", "id"), ("tasks", "name"), ("blueprints", "key")):
            seen: set[str] = set()
            for item in fields[kind]:
                names = [getattr(item, key), *getattr(item, "aliases", ())]
                for name in names:
                    if name in seen:
                        self.problem(kind, f"{name!r} is declared twice")
                    seen.add(name)


def _fits(kind: str, value: Any) -> bool:
    if kind in ("string", "secret"):
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, list)
