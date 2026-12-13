"""The credentials iron-proxy can swap, and the token mappings that say which token stands for which.

A mapping's `real_env_name` is the variable iron-proxy reads the real credential from (in its own environment);
the sandbox gets `proxy_token` under that name and every alias. Aliases name the SAME credential and collapse
into one mapping: every rule is `require: true`, and two require-rules on one host would reject each other's
requests (`main` ae1bfa1806, GOOGLE_API_KEY beside GEMINI_API_KEY).
"""

import hashlib
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Final

DEFAULT_TUNNEL_PORT: Final = 9090
MGMT_PORT_OFFSET: Final = 2  # tunnel_port is CONNECT/MITM, +1 the plain-HTTP forward, +2 the management API

# Hosts allowed by default for inference traffic; anything else is refused.
DEFAULT_ALLOWED_HOSTS: Final = (
    "openrouter.ai", "*.openrouter.ai", "api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com",
    "api.x.ai", "api.mistral.ai", "api.groq.com", "api.together.xyz", "api.deepseek.com", "inference.nousresearch.com",
)


@dataclass(frozen=True, slots=True)
class Provider:
    env_name: str
    hosts: tuple[str, ...]
    match_headers: tuple[str, ...] = ("Authorization",)
    aliases: tuple[str, ...] = ()


# Bearer-token providers first, then those authenticating with another header (iron-proxy v0.39's
# `match_headers` is case-insensitive; Anthropic and Azure SDKs may also send a Bearer token; Gemini's
# `?key=` form is covered by `match_query`).
PROVIDERS: Final = (
    Provider("OPENROUTER_API_KEY", ("openrouter.ai", "*.openrouter.ai")),
    Provider("OPENAI_API_KEY", ("api.openai.com",)),
    Provider("GROQ_API_KEY", ("api.groq.com",)),
    Provider("TOGETHER_API_KEY", ("api.together.xyz",)),
    Provider("DEEPSEEK_API_KEY", ("api.deepseek.com",)),
    Provider("MISTRAL_API_KEY", ("api.mistral.ai",)),
    Provider("XAI_API_KEY", ("api.x.ai",)),
    Provider("NOUS_API_KEY", ("inference.nousresearch.com",)),
    Provider("ANTHROPIC_API_KEY", ("api.anthropic.com",), ("x-api-key", "Authorization")),
    Provider("AZURE_OPENAI_API_KEY", ("*.openai.azure.com", "*.cognitiveservices.azure.com", "*.services.ai.azure.com"),
             ("api-key", "Authorization")),
    Provider("GEMINI_API_KEY", ("generativelanguage.googleapis.com",), ("x-goog-api-key",), ("GOOGLE_API_KEY",)),
)
BEARER_NAMES: Final = tuple(p.env_name for p in PROVIDERS[:8])

# Credentials a static header swap cannot replace (SigV4 signing, SDK-minted OAuth): a warning, not a mapping.
UNCOVERED: Final = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "GOOGLE_APPLICATION_CREDENTIALS")


@dataclass(frozen=True, slots=True)
class TokenMapping:
    proxy_token: str
    real_env_name: str
    upstream_hosts: tuple[str, ...]
    match_headers: tuple[str, ...] = ("Authorization",)
    alias_env_names: tuple[str, ...] = ()


def mint_token(prefix: str = "hermes-proxy") -> str:
    """A recognizable prefix and 128 random bits in hex (iron-proxy matches the whole value)."""
    return f"{prefix}-{hashlib.sha256(os.urandom(32)).hexdigest()[:32]}"


def discover(names: Iterable[str]) -> list[TokenMapping]:
    """One fresh mapping per known provider whose variable (or an alias of it) is among *names*."""
    present = set(names)
    return [TokenMapping(mint_token(p.env_name.lower().replace("_api_key", "")), p.env_name, p.hosts, p.match_headers,
                         p.aliases)
            for p in PROVIDERS if p.env_name in present or any(a in present for a in p.aliases)]


def uncovered(names: Iterable[str]) -> list[str]:
    present = set(names)
    return [name for name in UNCOVERED if name in present]


def merge(existing: Sequence[TokenMapping], discovered: Sequence[TokenMapping], *, rotate: bool) -> list[TokenMapping]:
    """The mappings to write: a provider already mapped keeps its token (sandboxes started with it keep working)
    while its hosts, headers and aliases follow *discovered*; `rotate` mints every token afresh; a provider no
    longer discovered is dropped."""
    kept = {} if rotate else {m.real_env_name: m.proxy_token for m in existing}
    return [replace(d, proxy_token=kept[d.real_env_name]) if d.real_env_name in kept else d for d in discovered]
