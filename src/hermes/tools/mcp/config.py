"""`mcp_servers.<name>.*`, `mcp.*` and `HERMES_SAFE_MODE`, parsed once into frozen types.

`parse()` reads the effective config tree (whose `${VAR}` / `${env:VAR}` references the config
layer already expanded) and resolves what is left: Cursor's context variables (`${userHome}`,
`${workspaceFolder}`, `${workspaceFolderBasename}`, `${pathSeparator}`, `${/}`) and references the
profile's environment can answer. A `url` or header that still holds a `${VAR}` fails its connect
closed, naming the variable; an `env` entry that was one whole unset reference is left out.

Every server keeps its place even when disabled (status and `hermes mcp list` show it); servers
the security screen refuses are listed apart in `rejected` and never start.
"""

import enum
import fnmatch
import hashlib
import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

SAFE_MODE_VAR = "HERMES_SAFE_MODE"
DEFAULT_TOOL_TIMEOUT = 300.0
DEFAULT_CONNECT_TIMEOUT = 60.0
DEFAULT_KEEPALIVE = 180.0
MIN_KEEPALIVE = 5.0
DEFAULT_RESULT_CHARS = 50_000
_REF = re.compile(r"\$\{([^}]+)\}")
_TRUE = frozenset({"true", "1", "yes", "on"})
_FALSE = frozenset({"false", "0", "no", "off"})
_DEPRECATED = ("connect_timeout", "keepalive_interval")


class Transport(enum.StrEnum):
    STDIO = "stdio"
    HTTP = "http"          # Streamable HTTP
    SSE = "sse"            # the legacy HTTP+SSE transport


def boolish(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, (bool, int, float)):
        return bool(value)
    if isinstance(value, str):
        word = value.strip().lower()
        if word in _TRUE:
            return True
        if word in _FALSE:
            return False
    return default


def _number(value: Any, default: float | None, *, floor: float = 0.0) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number) or number < floor:
        return default
    return number


def section(tree: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    """`tree[key]` when it is a mapping, else an empty one."""
    value = tree.get(key)
    return value if isinstance(value, Mapping) else {}


def server_enabled(raw: Mapping[str, Any]) -> bool:
    """`enabled` (default true) and not the legacy `disabled: true`."""
    return boolish(raw.get("enabled", True), True) and not boolish(raw.get("disabled", False), False)


@dataclass(frozen=True, slots=True)
class ToolFilter:
    """`tools.include` / `tools.exclude` (exact names or fnmatch globs; include wins, `[]` admits
    nothing) and whether the resource and prompt utility tools are offered."""

    include: tuple[str, ...] | None = None
    exclude: tuple[str, ...] = ()
    resources: bool = True
    prompts: bool = True

    @classmethod
    def parse(cls, raw: Any) -> ToolFilter:
        if not isinstance(raw, Mapping):
            return cls()
        include = _patterns(raw.get("include"))
        return cls(include=include, exclude=() if include is not None else _patterns(raw.get("exclude")) or (),
                   resources=boolish(raw.get("resources"), True), prompts=boolish(raw.get("prompts"), True))

    def allows(self, name: str) -> bool:
        if self.include is not None:
            return _matches(name, self.include)
        return not _matches(name, self.exclude)


def _patterns(value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple, set)):
        return tuple(str(item) for item in value)
    return None


def _matches(name: str, patterns: tuple[str, ...]) -> bool:
    return name in patterns or any(fnmatch.fnmatchcase(name, p) for p in patterns if any(c in p for c in "*?["))


@dataclass(frozen=True, slots=True)
class Sampling:
    """`sampling.*`: a server may ask this client's model for a completion (on unless turned off)."""

    enabled: bool = True
    max_rpm: int = 10
    timeout: float = 30.0
    max_tokens_cap: int = 4096
    model: str | None = None
    allowed_models: tuple[str, ...] = ()

    @classmethod
    def parse(cls, raw: Any) -> Sampling:
        raw = raw if isinstance(raw, Mapping) else {}
        allowed = raw.get("allowed_models")
        return cls(enabled=boolish(raw.get("enabled"), True),
                   max_rpm=int(_number(raw.get("max_rpm"), 10, floor=1) or 10),
                   timeout=_number(raw.get("timeout"), 30.0, floor=1) or 30.0,
                   max_tokens_cap=int(_number(raw.get("max_tokens_cap"), 4096, floor=1) or 4096),
                   model=str(raw["model"]) if raw.get("model") else None,
                   allowed_models=tuple(str(m) for m in allowed) if isinstance(allowed, list) else ())


@dataclass(frozen=True, slots=True)
class ServerConfig:
    """One `mcp_servers.<name>` entry, resolved. `identity` changes exactly when a running
    connection must be rebuilt; the other fields apply to the next call."""

    name: str
    transport: Transport
    command: str | None = None
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    cwd: str | None = None
    url: str | None = None
    headers: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    enabled: bool = True
    timeout: float = DEFAULT_TOOL_TIMEOUT
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    keepalive: float | None = None
    ssl_verify: bool | str = True
    client_cert: tuple[str, ...] = ()
    lazy: bool = False
    single_instance: bool = False
    idle_timeout: float | None = None
    max_lifetime: float | None = None
    tools: ToolFilter = ToolFilter()
    parallel: bool = False
    trust: str = "full"
    oauth: bool = False
    oauth_options: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    sampling: Sampling = Sampling()
    elicitation: bool = True
    elicitation_timeout: float = 300.0
    unresolved: tuple[str, ...] = ()       # `${VAR}` left in url/headers: the connect fails closed
    raw: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    @property
    def own_deadline(self) -> float | None:
        """The call budget the entry sets itself (`timeout`), None when it relies on the default: only an explicit
        one outlasts a round's deadline (`main` f30020ed5e registers `config.get("timeout")`)."""
        return self.timeout if self.raw.get("timeout") is not None else None

    @property
    def identity(self) -> str:
        """Digest of everything a live connection was built from."""
        keys = ("transport", "command", "args", "env", "cwd", "url", "headers", "ssl_verify", "client_cert", "oauth",
                "connect_timeout", "keepalive", "unresolved")
        body = json.dumps({k: _plain(getattr(self, k)) for k in keys}, sort_keys=True, default=str)
        return hashlib.sha256(body.encode()).hexdigest()[:16]

    @property
    def fingerprint(self) -> str:
        """`main`'s schema-cache key: sha256[:16] of command/args/url/transport/include/exclude."""
        raw = section(self.raw, "tools")
        body = json.dumps({"command": self.raw.get("command"), "args": self.raw.get("args"),
                           "url": self.raw.get("url"), "transport": self.raw.get("transport"),
                           "include": raw.get("include"), "exclude": raw.get("exclude")},
                          sort_keys=True, default=str)
        return hashlib.sha256(body.encode()).hexdigest()[:16]

    def launch_text(self) -> str:
        """What the server runs or contacts, for a consent line or a listing."""
        if self.url:
            return self.url
        return " ".join([self.command or "", *self.args]).strip()


def _plain(value: Any) -> Any:
    return dict(value) if isinstance(value, Mapping) else value


@dataclass(frozen=True, slots=True)
class Settings:
    """Everything MCP reads from config and environment, for one profile."""

    servers: Mapping[str, ServerConfig] = field(default_factory=lambda: MappingProxyType({}))
    rejected: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    warnings: tuple[str, ...] = ()
    discovery_timeout: float = 1.5
    single_query_timeout: float = 15.0
    concurrency: int = 4
    auto_reload: bool = True
    tool_call_timeout: float = DEFAULT_TOOL_TIMEOUT
    result_chars: int = DEFAULT_RESULT_CHARS
    safe_mode: bool = False

    def enabled(self) -> tuple[ServerConfig, ...]:
        return tuple(s for s in self.servers.values() if s.enabled)


@dataclass(frozen=True, slots=True)
class Context:
    """What `${...}` context variables resolve against."""

    environ: Mapping[str, str]
    cwd: str
    home_dir: str
    hermes_home: str


def interpolate(value: Any, ctx: Context) -> tuple[Any, tuple[str, ...]]:
    """*value* with every `${...}` it can resolve replaced, and the references left unresolved."""
    missed: list[str] = []
    contextual = {"userHome": ctx.home_dir, "workspaceFolder": ctx.cwd, "pathSeparator": os.sep, "/": os.sep,
                  "workspaceFolderBasename": os.path.basename(ctx.cwd.rstrip("/\\")) or ctx.cwd}

    def one(match: re.Match[str]) -> str:
        body = match[1].strip()
        if body in contextual:
            return contextual[body]
        name = body[4:].strip() if body.startswith("env:") else body
        found = ctx.environ.get(name)
        if not found:
            missed.append(name)
            return match[0]
        return found

    def walk(node: Any) -> Any:
        if isinstance(node, str):
            return _REF.sub(one, node) if "${" in node else node
        if isinstance(node, Mapping):
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(value), tuple(dict.fromkeys(missed))


def _transport(raw: Mapping[str, Any]) -> Transport | None:
    if raw.get("url"):
        return Transport.SSE if str(raw.get("transport") or "").strip().lower() == "sse" else Transport.HTTP
    return Transport.STDIO if raw.get("command") else None


def _string_map(value: Any) -> dict[str, str]:
    return {str(k): str(v) for k, v in value.items() if v is not None} if isinstance(value, Mapping) else {}


def _env(raw: Any, ctx: Context) -> dict[str, str]:
    """`env`, minus entries that were one whole reference to an unset variable."""
    out: dict[str, str] = {}
    for key, value in _string_map(raw).items():
        rendered, missed = interpolate(value, ctx)
        if missed and _REF.fullmatch(value.strip()):
            continue
        out[key] = rendered
    return out


def _lifecycle(raw: Mapping[str, Any], key: str) -> float | None:
    value = raw.get(key)
    if value is None and isinstance(raw.get("lifecycle"), Mapping):
        value = raw["lifecycle"].get(key)
    return _number(value, None) or None if value is not None else None


def _identity_header(raw: Any, profile: str) -> tuple[str, str] | None:
    if not isinstance(raw, Mapping) or not isinstance(raw.get("name"), str) or not raw["name"].strip():
        return None
    source = str(raw.get("value_from") or "static").strip().lower()
    if source == "profile":
        return raw["name"].strip(), profile
    value = raw.get("value")
    return (raw["name"].strip(), str(value)) if source == "static" and value is not None else None


def _cert(raw: Mapping[str, Any]) -> tuple[str, ...]:
    cert = raw.get("client_cert")
    if isinstance(cert, str) and cert:
        key = raw.get("client_key")
        return (cert, str(key)) if isinstance(key, str) and key else (cert,)
    if isinstance(cert, (list, tuple)):
        return tuple(str(c) for c in cert if c)
    return ()


def server(name: str, raw: Mapping[str, Any], ctx: Context, *, tool_timeout: float = DEFAULT_TOOL_TIMEOUT,
           profile: str = "default") -> ServerConfig | None:
    """One entry, or None when it names neither a `url` nor a `command`."""
    rendered, _ = interpolate({k: v for k, v in raw.items() if k != "env"}, ctx)
    transport = _transport(rendered)
    if transport is None:
        return None
    headers = _string_map(rendered.get("headers"))
    identity = _identity_header(rendered.get("identity_header"), profile)
    if identity is not None and not any(k.lower() == identity[0].lower() for k in headers):
        headers[identity[0]] = identity[1]
    unresolved: tuple[str, ...] = ()
    if transport is not Transport.STDIO:
        unresolved = tuple(dict.fromkeys(m[1] for text in (str(rendered["url"]), *headers.values())
                                         for m in _REF.finditer(text)))
    is_http = transport is not Transport.STDIO
    keepalive = _number(rendered.get("keepalive_interval"), DEFAULT_KEEPALIVE) if is_http else None
    elicitation = section(rendered, "elicitation")
    args = rendered.get("args")
    oauth = section(rendered, "oauth")
    ssl_verify = rendered.get("ssl_verify", True)
    return ServerConfig(
        name=name, transport=transport,
        command=str(rendered["command"]) if transport is Transport.STDIO else None,
        args=(str(args),) if isinstance(args, str) else tuple(str(a) for a in args or () if a is not None),
        env=MappingProxyType(_env(raw.get("env"), ctx)),
        cwd=str(rendered["cwd"]) if rendered.get("cwd") else None,
        url=str(rendered["url"]).strip() if is_http else None, headers=MappingProxyType(headers),
        enabled=server_enabled(raw),
        timeout=_number(rendered.get("timeout"), tool_timeout, floor=0.001) or tool_timeout,
        connect_timeout=_number(rendered.get("connect_timeout"), DEFAULT_CONNECT_TIMEOUT, floor=1)
        or DEFAULT_CONNECT_TIMEOUT,
        keepalive=max(MIN_KEEPALIVE, keepalive) if keepalive else None,
        ssl_verify=ssl_verify if isinstance(ssl_verify, str) else boolish(ssl_verify, True),
        client_cert=_cert(rendered), lazy=boolish(rendered.get("lazy"), False),
        single_instance=boolish(rendered.get("single_instance"), False),
        idle_timeout=_lifecycle(rendered, "idle_timeout_seconds"),
        max_lifetime=_lifecycle(rendered, "max_lifetime_seconds"),
        tools=ToolFilter.parse(rendered.get("tools")),
        parallel=boolish(rendered.get("supports_parallel_tool_calls"), False),
        trust="full" if rendered.get("trust") is None or str(rendered["trust"]).strip().lower() == "full"
        else "untrusted",
        oauth=str(rendered.get("auth") or "").strip().lower() == "oauth", oauth_options=MappingProxyType(dict(oauth)),
        sampling=Sampling.parse(rendered.get("sampling")),
        elicitation=boolish(elicitation.get("enabled"), True),
        elicitation_timeout=_number(elicitation.get("timeout"), 300.0, floor=1) or 300.0,
        unresolved=unresolved, raw=MappingProxyType(dict(raw)))


def _warnings(name: str, raw: Mapping[str, Any]) -> list[str]:
    found = [k for k in _DEPRECATED if k in raw]
    if isinstance(raw.get("oauth"), Mapping) and "timeout" in raw["oauth"]:
        found.append("oauth.timeout")
    out = [f"MCP server '{name}': '{key}' is deprecated and will be removed in a future release "
           "(internal defaults are recommended)" for key in found]
    for path in _padded(raw, ""):
        out.append(f"MCP server '{name}': config value '{path}' has hidden leading or trailing whitespace — this "
                   "often causes authentication or connection failures. Check for stray spaces/newlines in "
                   "config.yaml (or the referenced env var).")
    if raw.get("url") and raw.get("command"):
        out.append(f"MCP server '{name}' sets both 'url' and 'command'; using the url")
    return out


def _padded(value: Any, path: str) -> list[str]:
    if isinstance(value, str):
        return [path] if value != value.strip() else []
    if isinstance(value, Mapping):
        return [p for k, v in value.items() for p in _padded(v, f"{path}.{k}" if path else str(k))]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _padded(v, f"{path}[{i}]")]
    return []


def _seconds(tree: Mapping[str, Any], key: str, default: float) -> float:
    return _number(tree.get(key), default) or default


def _tool_call_timeout(tree: Mapping[str, Any]) -> float:
    mcp = section(section(tree, "timeouts"), "mcp")
    return _number(mcp.get("tool_call"), DEFAULT_TOOL_TIMEOUT, floor=0.001) or DEFAULT_TOOL_TIMEOUT


def parse(tree: Mapping[str, Any], ctx: Context, *, profile: str = "default") -> Settings:
    """The MCP settings of one effective config tree. Safe mode turns every server off."""
    from hermes.tools.mcp.screening import problems

    general, budget = section(tree, "mcp"), section(tree, "tool_budget")
    settings = Settings(
        discovery_timeout=_seconds(tree, "mcp_discovery_timeout", 1.5),
        single_query_timeout=_seconds(tree, "mcp_single_query_discovery_timeout", 15.0),
        concurrency=int(_number(general.get("discovery_concurrency"), 4) or 0),
        auto_reload=boolish(general.get("auto_reload_on_config_change"), True),
        tool_call_timeout=_tool_call_timeout(tree),
        result_chars=int(_number(budget.get("mcp_result_size_chars"), DEFAULT_RESULT_CHARS, floor=1)
                         or DEFAULT_RESULT_CHARS),
        safe_mode=boolish(ctx.environ.get(SAFE_MODE_VAR), False))
    raw_servers = tree.get("mcp_servers")
    if settings.safe_mode or not isinstance(raw_servers, Mapping):
        return settings
    servers: dict[str, ServerConfig] = {}
    rejected: dict[str, str] = {}
    warnings: list[str] = []
    for key, raw in raw_servers.items():
        name = str(key)
        if not isinstance(raw, Mapping):
            continue
        rendered = interpolate(dict(raw), ctx)[0]
        if issues := problems(name, rendered):
            rejected[name] = "; ".join(issues)
            warnings.append(f"Skipping suspicious MCP server '{name}': {rejected[name]}")
            continue
        parsed = server(name, raw, ctx, tool_timeout=settings.tool_call_timeout, profile=profile)
        if parsed is not None:
            servers[name] = parsed
            warnings += _warnings(name, rendered)
    return replace(settings, servers=MappingProxyType(servers), rejected=MappingProxyType(rejected),
                   warnings=tuple(warnings))
