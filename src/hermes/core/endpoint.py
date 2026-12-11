"""Endpoint URLs and provider names, each parsed once so "same endpoint" and "same provider" mean
one thing on every surface.

`Endpoint.parse` replaces the per-module base_url normalizers, which disagreed on host case,
default ports and path case, so one endpoint landed in two credential pools. `ProviderId.parse`
replaces the per-surface alias tables, which sent `qwen` to two providers with two credentials.

What `Endpoint` equality and hash compare, one decision per line:

- Scheme and host case are folded: DNS names and schemes are case-insensitive.
- A default port (http/ws 80, https/wss 443) equals no port; any other port is identity.
- A unicode host is its IDNA ASCII form. A label the stdlib codec (IDNA 2003) does not map back to
  itself raises: `faß` would become `fass`, another domain under IDNA 2008, so rendering would move
  the request to a host the user never named.
- A trailing dot on the host is dropped: the resolver treats `example.com.` as `example.com`.
- Trailing slashes, `.`/`..` segments, an empty query and any fragment are dropped: none changes
  the request a server receives (a fragment is never sent).
- Percent-escapes are uppercased and escaped unreserved characters decoded (RFC 3986 6.2.2).
- Path case is kept: RFC 3986 paths are case-sensitive and servers route on them (Azure
  deployment names), so folding would merge distinct endpoints and a rendered URL could 404.
- Inner empty segments are kept (`//v1` is not `/v1`): a server may route them differently.
- A non-empty query is identity, kept in order: Azure carries `api-version` there, and reordering
  parameters is not an RFC equivalence.
- `localhost`, `127.0.0.1` and `::1` are distinct endpoints: they are different sockets (a server
  bound to 127.0.0.1 does not answer on ::1), and rendering must reach the host the user named.
  `origin` folds every loopback host into one, because a credential for a loopback origin never
  leaves the machine whichever name reaches it; scheme and port still count, and `0.0.0.0` is a
  bind address, not loopback.
- Userinfo is never identity and never in `url`/`str()`/`repr()` (safe to log and to key a
  cache); `request_url` renders it back, so a request never loses it.
- Only http, https, ws and wss parse: an endpoint is something we send requests to. Whitespace,
  control characters and backslashes inside the URL raise, because HTTP clients disagree on how
  to read them and the host a client connects to must be the host this parse reports.

Provider ids are case-insensitive (`casefold`) and whitespace-stripped; a YAML integer name is its
decimal text; an unknown name passes through folded. Where the old surfaces disagreed, the
credential path (`hermes_cli/auth.py:resolve_provider`) decides; module stems name the old
normalizers that said otherwise:

- `qwen` is `qwen-oauth`; models, providers, model_normalize, fallback_config said `alibaba`, a
  DashScope key and so another credential.
- `google` is `gemini`; models, providers, model_normalize, fallback_config, image_routing kept
  `google`.
- `opencode` and `zen` are `opencode-zen`; providers, fallback_config said `opencode`.
- `kimi` and `moonshot` are `kimi-coding`; providers, fallback_config said `kimi-for-coding`,
  image_routing kept them.
- `Claude` is `anthropic`; image_routing matched case-sensitively and kept `claude`.
- `open-router` is `openrouter`; only auth_commands mapped it, the others passed it on to fail as
  an unknown provider.
- `openai` stays `openai`; providers, fallback_config said `openrouter`, the runtime `custom`.
"""

from __future__ import annotations

import ipaddress
import re
import string
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final
from urllib.parse import quote, urlsplit

from hermes.core import ids

_DEFAULT_PORTS: Final = {"http": 80, "https": 443, "ws": 80, "wss": 443}
_UNRESERVED: Final = frozenset(string.ascii_letters + string.digits + "-._~")
_PATH_SAFE: Final = "/:@!$&'()*+,;=%"  # quote() keeps letters, digits and "_.-~" on its own
_QUERY_SAFE: Final = _PATH_SAFE + "?"
_ESCAPE: Final = re.compile(r"%([0-9A-Fa-f]{2})")
_STRAY_PERCENT: Final = re.compile(r"%(?![0-9A-Fa-f]{2})")
_LABEL: Final = re.compile(r"[a-z0-9_-]+")


@dataclass(frozen=True, slots=True)
class Endpoint:
    """A network endpoint URL in canonical form. `parse` is the only constructor."""

    scheme: str  # http, https, ws or wss
    host: str  # lowercase ASCII name, or a compressed IP address without brackets
    port: int  # effective port: the scheme default when the URL names none
    path: str  # "" or "/a/b": no trailing slash, no dot segments
    query: str  # without "?"; "" when absent or empty
    userinfo: str = field(compare=False, repr=False)  # "user:password", verbatim; "" when absent

    @classmethod
    def parse(cls, text: str) -> Endpoint:
        """The endpoint `text` names; raises ValueError when it is not an http(s)/ws(s) URL with
        a host. The message never echoes the input, which may hold a password."""
        if not isinstance(text, str):
            raise ValueError("an endpoint URL must be text")
        raw = text.strip()
        if "\\" in raw or any(c.isspace() or not c.isprintable() for c in raw):
            raise ValueError("an endpoint URL may not hold whitespace, control characters or '\\'")
        try:
            parts = urlsplit(raw)
            port = parts.port
        except ValueError:
            raise ValueError("not a URL: malformed host or port") from None
        if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
            raise ValueError("not an http, https, ws or wss URL with a host")
        userinfo = parts.netloc.rpartition("@")[0]
        return cls(parts.scheme, _host(parts.hostname),
                   _DEFAULT_PORTS[parts.scheme] if port is None else port,
                   _path(parts.path), _clean(parts.query, _QUERY_SAFE), userinfo)

    @property
    def url(self) -> str:
        """Canonical text without userinfo; `Endpoint.parse(e.url) == e`."""
        return self._render("")

    @property
    def request_url(self) -> str:
        """`url` with the userinfo put back: the URL to send a request to."""
        return self._render(f"{self.userinfo}@" if self.userinfo else "")

    @property
    def origin(self) -> tuple[str, str, int]:
        """`(scheme, host, port)`, with every loopback host as `localhost`: the boundary a
        credential may cross (see the module docstring)."""
        return (self.scheme, "localhost" if self.is_loopback else self.host, self.port)

    @property
    def is_loopback(self) -> bool:
        """`localhost` or a loopback IP (127.0.0.0/8, ::1, ::ffff:127.x.y.z)."""
        if self.host == "localhost":
            return True
        try:
            ip = ipaddress.ip_address(self.host)
        except ValueError:
            return False
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            return ip.ipv4_mapped.is_loopback
        return ip.is_loopback

    def __str__(self) -> str:
        return self.url

    def _render(self, userinfo: str) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        port = "" if self.port == _DEFAULT_PORTS[self.scheme] else f":{self.port}"
        query = f"?{self.query}" if self.query else ""
        return f"{self.scheme}://{userinfo}{host}{port}{self.path}{query}"


def _host(name: str) -> str:
    """`name` as urlsplit's `hostname` gives it (lowercased, brackets removed), canonical."""
    if ":" in name:  # only an IPv6 literal keeps a colon here
        try:
            return ipaddress.IPv6Address(name).compressed
        except ValueError:
            raise ValueError("not a URL: malformed IPv6 host") from None
    name = name.rstrip(".")
    try:
        return str(ipaddress.IPv4Address(name))
    except ValueError:
        pass  # a DNS name
    labels = [label if label.isascii() else _idna(label) for label in name.split(".")]
    if not all(_LABEL.fullmatch(label) for label in labels):
        raise ValueError("not a URL: the host is not a DNS name or IP address")
    return ".".join(labels)


def _idna(label: str) -> str:
    try:
        ascii_label = label.encode("idna").decode("ascii")
        lossless = ascii_label.encode("ascii").decode("idna") == unicodedata.normalize("NFC", label)
    except UnicodeError:
        raise ValueError("not a URL: the host is not a valid IDNA name") from None
    if not lossless:
        raise ValueError("ambiguous host: IDNA 2003 maps this spelling to another name")
    return ascii_label


def _clean(component: str, safe: str) -> str:
    """Escape what may not appear raw, uppercase escapes, decode escaped unreserved characters."""
    if _STRAY_PERCENT.search(component):
        raise ValueError("not a URL: '%' that does not start a percent-escape")
    return _ESCAPE.sub(_unescape_unreserved, quote(component, safe=safe))


def _unescape_unreserved(match: re.Match[str]) -> str:
    char = chr(int(match[1], 16))
    return char if char in _UNRESERVED else f"%{match[1].upper()}"


def _path(raw: str) -> str:
    segments: list[str] = []
    for segment in _clean(raw, _PATH_SAFE).split("/")[1:]:  # a path after a host starts with "/"
        if segment == "..":
            if segments:
                segments.pop()
        elif segment != ".":
            segments.append(segment)
    return ("/" + "/".join(segments)).rstrip("/")


def _fold(text: str | int) -> str:
    if isinstance(text, bool) or not isinstance(text, (str, int)):
        raise ValueError("a provider name must be text or a YAML integer")
    name = str(text).strip().casefold()
    if not name:
        raise ValueError("empty provider name")
    return name


@dataclass(frozen=True, slots=True, eq=False)
class AliasTable:
    """Folded spelling -> canonical provider id, read-only. Closed: every id it yields maps to
    itself, so a parsed id re-parses to itself. `with_aliases` returns an extended copy."""

    entries: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "entries", MappingProxyType(dict(self.entries)))
        if any(self.entries.get(canonical) != canonical for canonical in self.entries.values()):
            raise ValueError("an alias table must map every id it yields to itself")

    def with_aliases(self, extra: Mapping[str, str | int]) -> AliasTable:
        """This table plus `extra` (alias -> provider), as a plugin declares them. A spelling
        already in the table keeps its id, as built-in names did over plugin aliases; an alias
        aimed at an alias lands on that alias's id."""
        merged = dict(self.entries)
        for alias, target in extra.items():
            canonical = merged.setdefault(_fold(target), _fold(target))
            merged.setdefault(_fold(alias), canonical)
        return AliasTable(merged)


# One row per canonical id that has other spellings; any other name is its own id.
_GROUPS: Final[dict[str, tuple[str, ...]]] = {
    "actual": ("aci", "actual-computer", "actualcomputer"),
    "ai-gateway": ("ai_gateway", "aigateway", "vercel", "vercel-ai-gateway"),
    "alibaba": ("alibaba-cloud", "aliyun", "dashscope", "qwen-dashscope"),
    "alibaba-cn": ("alibaba-cloud-cn", "dashscope-cn"),
    "alibaba-coding-plan": ("alibaba-coding", "alibaba_coding", "alibaba_coding_plan", "dashscope-coding"),
    "alibaba-coding-plan-cn": ("alibaba-coding-cn", "dashscope-coding-cn"),
    "alibaba-token-plan": ("dashscope-token-plan",),
    "alibaba-token-plan-cn": ("dashscope-token-plan-cn",),
    "anthropic": ("claude", "claude-code", "claude-oauth"),
    "arcee": ("arcee-ai", "arceeai"),
    "azure-foundry": ("azure", "azure-ai", "azure-ai-foundry"),
    "bedrock": ("amazon", "amazon-bedrock", "aws", "aws-bedrock"),
    "commandcode": ("commandcode-chat",),
    "commandcode-anthropic": ("commandcode-claude",),
    "custom": ("llama-cpp", "llama.cpp", "llamacpp", "local", "ollama", "vllm"),
    "deepinfra": ("deep-infra", "deepinfra-ai"),
    "deepseek": ("deep-seek", "deepseek-chat"),
    "fireworks": ("fireworks-ai", "fw"),
    "gemini": ("google", "google-ai-studio", "google-gemini"),
    "gmi": ("gmi-cloud", "gmicloud"),
    "huggingface": ("hf", "hugging-face", "huggingface-hub"),
    "kilocode": ("kilo", "kilo-code", "kilo-gateway"),
    "kimi-coding": ("kimi", "kimi-for-coding", "moonshot"),
    "kimi-coding-cn": ("kimi-cn", "moonshot-cn"),
    "lmstudio": ("lm-studio", "lm_studio"),
    "meta-ai": ("meta", "model-api", "msl", "muse", "muse-spark"),
    "minimax": ("mini-max",),
    "minimax-cn": ("minimax-china", "minimax_cn"),
    "minimax-oauth": ("minimax-global", "minimax-oauth-io", "minimax-portal", "minimax_oauth"),
    "nebius-token-factory": ("nebius", "nebius-tf", "nebius-tokenfactory", "token-factory", "tokenfactory"),
    "nous": ("nous-portal", "nousresearch"),
    "novita": ("novita-ai", "novitaai"),
    "nvidia": ("build-nvidia", "nemotron", "nim", "nvidia-nim"),
    "ollama-cloud": ("ollama_cloud",),
    "openai-codex": ("chatgpt", "chatgpt-codex", "codex", "openai_codex"),
    "opencode-go": ("go", "opencode-go-sub", "opencode_go"),
    "opencode-zen": ("opencode", "opencode_zen", "zen"),
    "openrouter": ("open-router", "or"),
    "qwen-oauth": ("qwen", "qwen-cli", "qwen-portal"),
    "router": ("ramp", "ramp-router", "router.com"),
    "stepfun": ("step", "stepfun-coding-plan"),
    "tencent-tokenhub": ("tencent", "tencent-cloud", "tencentmaas", "tokenhub"),
    "tencent-tokenplan": ("tencent-lkeap", "tokenplan"),
    "upstage": ("solar",),
    "vertex": ("gcp-vertex", "google-vertex", "vertex-ai", "vertexai"),
    "xai": ("grok", "x-ai", "x.ai"),
    "xai-oauth": ("grok-oauth", "x-ai-oauth", "xai-grok-oauth"),
    "xiaomi": ("mimo", "xiaomi-mimo"),
    "zai": ("glm", "z-ai", "z.ai", "zhipu"),
}

ALIASES: Final = AliasTable({}).with_aliases(
    {spelling: canonical for canonical, aliases in _GROUPS.items() for spelling in (canonical, *aliases)})


def provider_id(text: str | int, table: AliasTable = ALIASES) -> ids.ProviderId:
    """The canonical provider id (`hermes.core.ids.ProviderId`) for any spelling: an alias, any
    case, surrounding whitespace, a YAML integer. An unknown name passes through folded. Raises
    ValueError on an empty name or a value that is not text or an integer."""
    name = _fold(text)
    return ids.ProviderId(table.entries.get(name, name))


@dataclass(frozen=True, slots=True)
class ProviderId:
    """Superseded by `provider_id()` and the `hermes.core.ids.ProviderId` brand (a `str`, no
    unwrapping); kept until its last callers (`hermes.model`) move, then removed."""

    name: str

    @classmethod
    def parse(cls, text: str | int, table: AliasTable = ALIASES) -> ProviderId:
        """The canonical id for any spelling: an alias, any case, surrounding whitespace, a YAML
        integer. An unknown name passes through folded. Raises ValueError on an empty name or a
        value that is not text or an integer (a YAML boolean, None, a list)."""
        name = _fold(text)
        return cls(table.entries.get(name, name))

    def __str__(self) -> str:
        return self.name
