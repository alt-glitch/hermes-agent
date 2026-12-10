"""Static model facts: the family context-window table, family predicates, and host -> provider rows.

``DEFAULT_CONTEXT_LENGTHS`` answers only after every provider-aware source missed. It is matched by
:class:`~providers.metadata.model_id.ContextTable` (tokens, most specific first), so a specific key needs
no length trick to beat its catch-all and dict order is cosmetic.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterator, Mapping

from providers.endpoint import Endpoint
from providers.metadata.model_id import ContextTable, ModelId

DEFAULT_FALLBACK_CONTEXT = 256_000  # the warned default when nothing knows the model
# Sessions, model switches and cron jobs reject models below this (too little working memory).
MINIMUM_CONTEXT_LENGTH = 64_000

# Keys as vendors spell them; ``ContextTable`` lowercases them when it compiles the table (CTX-LENGTH).
DEFAULT_CONTEXT_LENGTHS: dict[str, int] = {
    # Anthropic: bare ids only (prefixed ids resolve via OpenRouter/models.dev).
    "claude-fable-5": 1000000, "claude-fable": 1000000, "claude-mythos": 1000000, "claude-opus-5": 1000000, "claude-sonnet-5": 1000000, "claude-haiku-5": 1000000,
    "claude-opus-4-8": 1000000, "claude-opus-4.8": 1000000, "claude-opus-4-7": 1000000, "claude-opus-4.7": 1000000,
    "claude-opus-4-6": 1000000, "claude-sonnet-4-6": 1000000, "claude-opus-4.6": 1000000, "claude-sonnet-4.6": 1000000,
    "claude": 200000,  # older Claude models (Haiku 4.5 too; Haiku 5.5 is 1M)
    # OpenAI direct-API windows (Codex OAuth has its own caps). 5.4-nano/-mini are 400k, not 1.05M;
    # gpt-5.3-codex-spark is OAuth-only and listed so "gpt-5" (400k) doesn't win; bare gpt-5.6 aliases Sol.
    "gpt-6.2-astra": 1050000, "gpt-6.2-sol": 1050000,
    "gpt-6-astra": 1050000,  # also matches -pro (verified live on OpenRouter)
    "gpt-6.1-sol": 1050000, "gpt-6.1-terra": 1050000,
    "gpt-6-sol": 1050000, "gpt-6-luna": 1050000,
    "gpt-5.6": 1050000, "gpt-5.6-luna": 1050000, "gpt-5.6-terra": 1050000, "gpt-5.6-sol": 1050000, "gpt-5.5": 1050000,
    "gpt-5.4-nano": 400000, "gpt-5.4-mini": 400000, "gpt-5.4": 1050000,
    "gpt-5.3-codex-spark": 128000, "gpt-5.1-chat": 128000, "gpt-5": 400000,
    "gpt-4.1": 1047576, "gpt-4": 128000,
    # Google / Gemma ("gemma4" is Ollama-style naming, e.g. gemma4:31b-cloud)
    "gemini": 1048576,
    "gemma-4": 256000, "gemma4": 256000, "gemma-4-31b": 256000, "gemma-3": 131072, "gemma": 8192,
    # DeepSeek: V4 family is 1M; deepseek-chat/-reasoner alias v4-flash modes; deepseek-flash is the
    # version-less canonical id (https://api-docs.deepseek.com/zh-cn/quick_start/pricing).
    "deepseek-v4-pro": 1_000_000, "deepseek-v4.1-flash": 1_000_000, "deepseek-v4-flash": 1_000_000, "deepseek-chat": 1_000_000,
    "deepseek-reasoner": 1_000_000, "deepseek-flash": 1_000_000, "deepseek": 128000,
    # Meta; Muse Spark family is 1M (bare "muse" would match muse-image/muse-voice); Thinking Machines inkling.
    "llama": 131072, "muse-spark-1.3": 1_048_576, "muse-spark": 1_048_576, "inkling": 1_048_576,
    # Qwen (https://help.aliyun.com/zh/model-studio/developer-reference/; qwen3-max = 256K Coding Plan snapshot)
    "qwen3.8-max": 1_000_000, "qwen3.8-flash": 1_000_000, "qwen3.6-plus": 1048576, "qwen3.7-plus": 1048576,
    "qwen3-coder-plus": 1000000, "qwen3-coder": 262144, "qwen3-max": 262144, "qwen": 131072,
    # MiniMax: M4 / M3 are 1M; M2.x is 204,800.
    "minimax-m4": 1000000, "minimax-m3": 1000000, "minimax": 204800,
    # GLM: 5.3 / -flash / -flashx and 5.2 1,048,576; 5 / 5.1 / 4.7 / 4.6 204,800; *-turbo / 4.7-flash(x) 202,752.
    # The OpenRouter :free variant of 5.2 is capped.
    "glm-5.3": 1_048_576, "glm-5.3-flash": 1_048_576, "glm-5.3:batch": 1_048_576, "glm-5.3:us": 1_048_576,
    "glm-5.3-flash:batch": 1_048_576, "glm-5.3-flash:us": 1_048_576, "glm-5.3-flashx": 1_048_576,
    "glm-5.2": 1_048_576, "glm-5.2:free": 256_000,
    "glm-5.1": 204_800, "glm-5-turbo": 202752, "glm-5v-turbo": 202752, "glm-5": 204_800,
    "glm-4.7-flashx": 202752, "glm-4.7-flash": 202752, "glm-4.7": 204_800, "glm-4.6v": 131072, "glm-4.6": 204_800, "glm": 202752,
    # xAI: /v1/models returns no context_length (docs.x.ai). grok-composer is OAuth-only (200k usable);
    # grok-build-latest aliases grok-4.5; "grok" is the catch-all.
    "grok-composer": 200000, "grok-build-latest": 500000, "grok-build": 256000, "grok-code-fast": 256000,
    "grok-2-vision": 8192, "grok-4-fast": 2000000, "grok-4.20": 1000000,
    "grok-4.7": 500000, "grok-4.6": 500000, "grok-4.5": 500000, "grok-4.3": 1000000, "grok-4": 256000,
    "grok-3": 131072, "grok-2": 131072, "grok": 131072,
    # Kimi: K3 is 1 Mi; older Kimi 256K.
    "kimi-k3": 1_048_576, "kimi": 262144,
    # Upstage Solar: /v1/models returns no context_length; later generations default to 512K ("solar-").
    "solar-open2": 262144, "solar-pro3": 131072, "solar-pro2": 65536, "solar-mini": 32768, "solar-": 524288,
    # Tencent Hunyuan; Amazon Ergo
    "hy4-preview": 1_048_576, "hy3-preview": 262144, "hy3": 262144, "ergo-1": 1_048_576,
    # Stealth models; NVIDIA Nemotron (128K except 3.5 Lightning and 3.5 Super); Poolside Laguna; Arcee; OpenRouter.
    "x-preview-f": 1_048_576, "ox-alpha": 1_048_576, "union-alpha": 262144,
    "nemotron-3.5-lightning": 1_000_000, "nemotron-3.5-super-vl": 1_000_000, "nemotron": 131072,
    "laguna-s-2.1": 262144, "laguna-xs-2.1": 262144, "trinity": 262144, "elephant": 262144,
    # Hugging Face Inference Providers (org/name ids)
    "Qwen/Qwen3.5-397B-A17B": 131072, "Qwen/Qwen3.5-35B-A3B": 131072, "deepseek-ai/DeepSeek-V3.2": 65536,
    "moonshotai/Kimi-K2.5": 262144, "moonshotai/Kimi-K2.6": 262144, "moonshotai/Kimi-K2-Thinking": 262144,
    "MiniMaxAI/MiniMax-M2.5": 204800, "XiaomiMiMo/MiMo-V2-Flash": 262144,
    "mimo-v2.6-pro-ultraspeed": 1048576, "mimo-v2.6-pro": 1048576, "mimo-v2.6-flash": 1048576,
    "mimo-v2-pro": 1048576, "mimo-v2.5-pro": 1048576, "mimo-v2.5": 1048576, "mimo-v2-omni": 262144, "mimo-v2-flash": 262144,
    "zai-org/GLM-5": 202752,
}


@functools.cache
def default_table() -> ContextTable:
    return ContextTable.of(DEFAULT_CONTEXT_LENGTHS)


def table_lookup(model: str | ModelId) -> tuple[str, int] | None:
    """The most specific ``(key, window)`` of ``DEFAULT_CONTEXT_LENGTHS`` for *model*, or None."""
    return default_table().lookup(model)


# Keys added AFTER their model was reachable through a shorter catch-all (or the 256K fallback): older
# builds persisted that smaller value. Only keys whose window is above every shorter matching key.
PRE_CATALOG_STALE_KEYS = frozenset({
    "minimax-m3", "muse-spark-1.3", "muse-spark", "grok-4.3", "grok-4.6", "grok-4.7",
    "grok-4-fast", "grok-4.20", "claude-haiku-5", "gpt-5.6", "qwen3.6-plus",
    "deepseek-flash", "deepseek-v4.1-flash", "deepseek-v4-flash", "deepseek-v4-pro", "deepseek-chat", "deepseek-reasoner",
})


def stale_pre_catalog_entry(model: str, cached: int) -> bool:
    """A persisted window left by a build that predates the model's own key: the model resolves to a
    ``PRE_CATALOG_STALE_KEYS`` key and *cached* is at most the largest shorter catch-all (or 256K)."""
    matches = default_table().matches(model)
    if not matches:
        return False
    specific_key, specific_value = matches[0]
    if specific_key not in PRE_CATALOG_STALE_KEYS or cached >= specific_value:
        return False
    shorter = [value for key, value in matches[1:] if len(key) < len(specific_key)]
    return cached <= max(shorter, default=DEFAULT_FALLBACK_CONTEXT)


def suggests_kimi(model: str) -> bool:
    lower = model.lower()
    return lower.startswith("kimi") or "moonshot" in lower


def suggests_minimax_m3(model: str) -> bool:
    """MiniMax M3 on any surface (models.dev underreports it; cache-control gating reads it too)."""
    return "minimax-m3" in model.lower()


def suggests_stale_32k_underreport(model: str) -> bool:
    """Kimi and MiniMax families, which catalogs have wrongly reported as 32K."""
    lower = model.lower()
    return suggests_kimi(model) or lower.startswith("minimax") or "minimaxai/" in lower


# xAI Grok models that ACCEPT ``reasoning.effort`` (verified live against /v1/responses); unlisted Grok
# models 400 on it. grok-4.5/4.6 accept low/medium/high but reject "none", unlike grok-4.3.
_GROK_EFFORT_CAPABLE_PREFIXES = ("grok-3-mini", "grok-4.20-multi-agent", "grok-4.3", "grok-4.5", "grok-4.6")
# OpenAI chat-era families that 400 on ANY ``reasoning`` field; ``ft:<base>:...`` inherits the base.
_OPENAI_NON_REASONING_RE = re.compile(r"^(?:ft:)?(?:gpt-3\.5|gpt-4(?![0-9])|chatgpt-)")
# Claude models that accept ``speed: "fast"`` (exact ids: Opus 4.7 errors, Opus 4.6 silently bills standard).
_ANTHROPIC_FAST_MODE_MODELS = frozenset({"claude-opus-4-8", "claude-opus-5", "claude-opus-5-5", "claude-fable-5-2", "claude-mythos-5-2"})


def grok_supports_reasoning_effort(model: str) -> bool:
    """Allowlist check (aggregator prefixes stripped); unknown Grok models get no effort dial."""
    name = (model or "").strip().lower().rsplit("/", 1)[-1]
    return bool(name) and name.startswith(_GROK_EFFORT_CAPABLE_PREFIXES)


def openai_model_rejects_reasoning(model: str) -> bool:
    """An OpenAI model (``openai/`` stripped) that rejects the Responses ``reasoning`` parameter outright."""
    return bool(_OPENAI_NON_REASONING_RE.match((model or "").strip().lower().rsplit("/", 1)[-1]))


def is_grok_46_family(model: str) -> bool:
    name = (model or "").strip().lower().replace("_", "-").rsplit("/", 1)[-1]
    return name == "grok-4.6" or name.startswith("grok-4.6-")


def is_anthropic_fast_mode_model(model: str | None) -> bool:
    """Whether *model* accepts Anthropic fast mode: vendor-prefixed, dotted, variant and dated spellings
    count (``anthropic/claude-opus-5.5``, ``claude-opus-4-8-20260601``); ``...-fast`` ids do not."""
    name = str(model or "").strip().lower().split(":", 1)[0].rsplit("/", 1)[-1]
    name = re.sub(r"(\d)\.(\d)", r"\1-\2", name)
    return re.sub(r"-\d{8}$", "", name) in _ANTHROPIC_FAST_MODE_MODELS


# Windows confirmed for one provider endpoint only: Kimi Coding serves K3 at 1 Mi only on api.kimi.com/coding;
# NVIDIA NIM serves deepseek-v4-pro at 262,144 while DeepSeek's native endpoint is 1M.
_ENDPOINT_SCOPED_CONTEXT = (
    ("api.kimi.com", frozenset({"/coding", "/coding/v1"}), frozenset({"k3", "kimi-k3", "kimi-k3-cot"}), 1_048_576),
    ("integrate.api.nvidia.com", frozenset({"/v1"}), frozenset({"deepseek-ai/deepseek-v4-pro"}), 262_144),
)


def endpoint_scoped_context(model: str, endpoint: Endpoint | None) -> int | None:
    if endpoint is None or endpoint.scheme != "https" or endpoint.port is not None:
        return None
    key = model.strip().lower()
    return next((ctx for host, paths, models, ctx in _ENDPOINT_SCOPED_CONTEXT
                 if endpoint.host == host and endpoint.path in paths and key in models), None)


# Host (or any subdomain) -> provider; profiles claim more hosts (``providers.profile_for_host``).
_STATIC_HOSTS: dict[str, str] = {
    "api.openai.com": "openai", "chatgpt.com": "openai", "api.anthropic.com": "anthropic",
    "api.z.ai": "zai", "open.bigmodel.cn": "zai",
    "api.moonshot.ai": "kimi-coding", "api.moonshot.cn": "kimi-coding-cn", "api.kimi.com": "kimi-coding",
    "api.stepfun.ai": "stepfun", "api.stepfun.com": "stepfun", "api.arcee.ai": "arcee",
    "api.minimax.io": "minimax", "api.minimaxi.com": "minimax", "api.minimax.chat": "minimax",
    "dashscope.aliyuncs.com": "alibaba", "dashscope-intl.aliyuncs.com": "alibaba", "portal.qwen.ai": "qwen-oauth",
    "openrouter.ai": "openrouter", "generativelanguage.googleapis.com": "gemini",
    "inference-api.nousresearch.com": "nous", "api.deepseek.com": "deepseek",
    "api.fireworks.ai": "fireworks", "opencode.ai": "opencode-go", "api.x.ai": "xai", "cli-chat-proxy.grok.com": "xai",
    "integrate.api.nvidia.com": "nvidia", "api.xiaomimimo.com": "xiaomi", "xiaomimimo.com": "xiaomi",
    "api.gmi-serving.com": "gmi", "api.novita.ai": "novita",
    "tokenhub.tencentmaas.com": "tencent-tokenhub", "api.lkeap.cloud.tencent.com": "tencent-tokenplan",
    "ollama.com": "ollama-cloud",
}


_host_rows_memo: tuple[tuple, dict[str, str]] = ((), {})


def host_rows() -> dict[str, str]:
    """The static rows, then each registered profile's base-URL host they do not shadow. Read live (a
    plugin registered after import is seen, importing this module discovers nothing), rebuilt only when
    the registered profiles change."""
    global _host_rows_memo
    from providers import list_providers

    profiles = tuple(list_providers())
    seen, rows = _host_rows_memo
    if len(seen) == len(profiles) and all(a is b for a, b in zip(seen, profiles, strict=True)):
        return rows
    rows = dict(_STATIC_HOSTS)
    for profile in profiles:
        host = profile.get_hostname()
        if host and host not in rows:
            rows[host] = profile.name
    _host_rows_memo = (profiles, rows)
    return rows


class _HostTable(Mapping[str, str]):
    """:func:`host_rows` as a mapping, for callers that iterate ``_URL_TO_PROVIDER``."""

    def __getitem__(self, host: str) -> str:
        return host_rows()[host]

    def __iter__(self) -> Iterator[str]:
        return iter(host_rows())

    def __len__(self) -> int:
        return len(host_rows())


URL_TO_PROVIDER: Mapping[str, str] = _HostTable()


def host_of(url: str | None) -> str:
    """Lowercased host of a base URL (a scheme-less ``host[:port]`` reads as http), or ""."""
    text = (url or "").strip()
    parsed = Endpoint.parse(text if "://" in text else f"http://{text}") if text else None
    return parsed.host if parsed else ""


def host_matches(url: str | None, domain: str) -> bool:
    """*url*'s host is *domain* or a subdomain of it."""
    host, domain = host_of(url), domain.strip().lower().rstrip(".")
    return bool(host and domain) and (host == domain or host.endswith("." + domain))


def infer_provider_from_url(base_url: str) -> str | None:
    """The provider a base URL belongs to (profile host claims first, then the host table), or None."""
    host = host_of(base_url)
    if not host:
        return None
    from providers import profile_for_host

    if (profile := profile_for_host(base_url, metadata=True)) is not None:
        return profile.name
    for domain, provider in host_rows().items():
        if host == domain or host.endswith("." + domain):
            return provider
    return "vertex" if host.endswith("-aiplatform.googleapis.com") else None


_OLLAMA_TAG_RE = re.compile(r"^(\d+\.?\d*b|latest|stable|q\d|fp?\d|instruct|chat|coder|vision|text)", re.IGNORECASE)


def strip_provider_prefix(model: str) -> str:
    """``local:m`` -> ``m`` for a registered provider prefix; an Ollama ``model:tag`` whose model half is a
    provider name (``qwen:0.5b``) is kept."""
    if ":" not in model or model.startswith("http"):
        return model
    prefix, suffix = model.split(":", 1)
    from providers import get_provider_profile

    if get_provider_profile(prefix.strip().lower()) is not None and not _OLLAMA_TAG_RE.match(suffix.strip()):
        return suffix
    return model
