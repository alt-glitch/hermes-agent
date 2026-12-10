"""Reasoning settings and how each chat-completions dialect puts them on the wire.

`Reasoning` is the parsed setting (`None` everywhere means "unset": the provider's default applies).
A dialect is a pure function `(reasoning, model, context) -> body fields`; a provider row names
its dialect (per model, through rules) in `providers.toml`. The vocabularies are the vendors'
documented levels; `clamp` never escalates cost.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

LADDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
OPENAI_COMPAT = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
CONFIG_WORDS = frozenset(LADDER[1:])
XHIGH_IS_MAX = {"xhigh": "max"}

DEEPSEEK_V4 = ("low", "medium", "high", "max")
KIMI_K3 = ("low", "high", "max")
KIMI_K2 = ("low", "medium", "high")
KIMI_K3_OVERRIDES = {"medium": "high", "xhigh": "max"}
GLM52 = ("high", "max")
GLM53 = ("low", "medium", "high", "max")
LOW_MEDIUM_HIGH = ("low", "medium", "high")
ACTUAL = ("none", "low", "medium", "high", "max")
OX_ALPHA = ("low", "high", "max")
OLLAMA_CLOUD = ("none", "low", "medium", "high", "max")


@dataclass(frozen=True, slots=True)
class Reasoning:
    """`enabled=False` turns thinking off; `effort` is a level (verbatim from a dict setting)."""

    enabled: bool
    effort: str | None = None

    @property
    def requested(self) -> str | None:
        """The explicit level, or None when off or no level was given."""
        return (self.effort or "").strip().lower() or None if self.enabled else None

    @property
    def off(self) -> bool:
        """Off by switch, or by the `none` level some surfaces send for "thinking off"."""
        return not self.enabled or self.requested == "none"


def parse_reasoning(raw: Any) -> Reasoning | None:
    """`agent.reasoning_effort` (or a section's `reasoning_effort`) as users write it: false, none
    or disabled turn it off, a ladder word is a level, a dict passes its level through verbatim
    (relays with their own tier names), anything else is unset."""
    if raw is None or raw is True:
        return None
    if isinstance(raw, dict):
        if raw.get("enabled", True) is False:
            return Reasoning(False)
        level = str(raw.get("effort") or "").strip()
        return Reasoning(True, level) if level else None
    word = str(raw).strip().lower()
    if word in ("none", "false", "disabled"):
        return Reasoning(False)
    return Reasoning(True, word) if word in CONFIG_WORDS else None


def clamp(effort: str | None, supported: tuple[str, ...], overrides: Mapping[str, str] | None = None) -> str | None:
    """*effort* onto *supported*: a declared override first, then itself when supported or not a ladder
    word, else the nearest weaker supported level ("none" never stands in for an enabled ask), else
    the weakest one."""
    requested = (effort or "").strip().lower()
    if not requested or not supported or requested in supported:
        return effort
    if overrides and overrides.get(requested) in supported:
        return overrides[requested]
    if requested not in LADDER:
        return effort
    candidates = [level for level in supported if level != "none" and level in LADDER]
    if not candidates:
        return effort
    weaker = [level for level in candidates if LADDER.index(level) < LADDER.index(requested)]
    return max(weaker, key=LADDER.index) if weaker else min(candidates, key=LADDER.index)


def clamp_reasoning(reasoning: Reasoning | None, supported: tuple[str, ...] = OPENAI_COMPAT) -> Reasoning | None:
    """The entry clamp of every OpenAI-compatible request: Hermes' own `ultra` never reaches a wire."""
    if reasoning is None or not reasoning.effort:
        return reasoning
    effort = reasoning.effort.strip().lower()
    clamped = clamp(effort, supported)
    return reasoning if clamped == effort else Reasoning(reasoning.enabled, clamped)


@dataclass(frozen=True, slots=True)
class Context:
    """What a dialect may read besides the setting and the model."""

    host: str = ""
    port: int = 0
    path: str = ""
    supports_reasoning: bool = False
    auxiliary: bool = False


Dialect = Callable[[Reasoning | None, str, Context], dict[str, Any]]


def _flat(model: str) -> str:
    return model.strip().lower().rsplit("/", 1)[-1]


def _host_is(context: Context, domain: str) -> bool:
    return context.host == domain or context.host.endswith("." + domain)


def nothing(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    return {}


def custom(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Any OpenAI-compatible endpoint: top-level `reasoning_effort`; off is `none` (Ollama also takes
    `think: false`), except for models that always think and refuse it."""
    if reasoning is None:
        return {}
    if reasoning.off:
        body: dict[str, Any] = {"reasoning_effort": "low" if _flat(model) in ("minimax-m4", "minimax-m3.1-flash")
                                else "none"}
        if context.port == 11434 or context.host == "ollama.com" or context.host.endswith(".ollama.com") \
                or "ollama" in context.host.split("."):
            body["think"] = False
        return body
    effort = reasoning.requested
    if not effort:
        return {}
    if _host_is(context, "api.groq.com"):
        return {"reasoning_effort": "default"}
    return {"reasoning_effort": clamp(effort, OPENAI_COMPAT)}


def passthrough(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Fireworks: the level as given; off is `none`."""
    if reasoning is None:
        return {}
    if not reasoning.enabled:
        return {"reasoning_effort": "none"}
    return {"reasoning_effort": reasoning.effort} if reasoning.effort else {}


def deepinfra(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """A per-model server default applies when absent, so unset sends nothing; `none` is the off switch."""
    if reasoning is not None and not reasoning.enabled:
        return {"reasoning_effort": "none"}
    effort = clamp(reasoning.requested if reasoning else None, OPENAI_COMPAT)
    return {"reasoning_effort": effort} if effort in OPENAI_COMPAT else {}


_NEBIUS_REASONING = ("deepseek-r1", "deepseek-v4", "deepseek-reasoner", "gpt-oss", "glm-5", "kimi-k2", "minimax-m2",
                     "qwen3")


def nebius(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    if not context.supports_reasoning and not any(marker in _flat(model) for marker in _NEBIUS_REASONING):
        return {}
    effort = (reasoning.effort if reasoning else None) or "medium"
    if reasoning is not None and (not reasoning.enabled or effort.strip().lower() in ("none", "off", "disabled")):
        return {}
    return {"reasoning_effort": clamp(effort.strip().lower(), LOW_MEDIUM_HIGH) or "medium"}


_SOLAR_NON_REASONING = re.compile(r"solar-mini(?:[-:.@]|$)|syn-pro")


def upstage(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Solar's server default is reasoning off, wrong for agent work: unset means medium."""
    if _SOLAR_NON_REASONING.search(model.strip().lower()):
        return {}
    if reasoning is None or (reasoning.enabled and not reasoning.effort):
        return {"reasoning_effort": "medium"}
    if not reasoning.enabled:
        return {}
    effort = reasoning.effort.strip().lower() if reasoning.effort else ""
    if effort == "minimal":
        return {}
    mapped = clamp(effort, LOW_MEDIUM_HIGH)
    if mapped not in LOW_MEDIUM_HIGH:
        mapped = "high" if effort not in LADDER else None
    return {"reasoning_effort": mapped} if mapped else {}


def tokenhub(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    if reasoning is None or not reasoning.enabled:
        return {}
    effort = reasoning.requested
    return {"reasoning_effort": "high" if effort is None else clamp(effort, LOW_MEDIUM_HIGH) or "high"}


def _toggle(reasoning: Reasoning | None, efforts: tuple[str, ...], overrides: Mapping[str, str] | None = None, *,
            always: bool = False) -> dict[str, Any]:
    """The Moonshot/DeepSeek switch: `thinking.type` and a top-level `reasoning_effort`. Moonshot 400s
    when both are sent, so by default a level replaces the switch; DeepSeek wants the switch on every
    request (*always*). A requested `none` is no level there: the plain switch goes."""
    if reasoning is not None and not reasoning.enabled:
        return {"thinking": {"type": "disabled"}}
    effort = reasoning.requested if reasoning else None
    clamped = clamp(None if effort == "none" else effort, efforts, overrides)
    if clamped in efforts:
        return {**({"thinking": {"type": "enabled"}} if always else {}), "reasoning_effort": clamped}
    return {"thinking": {"type": "enabled"}}


def _deepseek_thinks(model: str) -> bool:
    flat = _flat(model)
    return (flat.startswith("deepseek-v") and not flat.startswith("deepseek-v3")) or flat in (
        "deepseek-flash", "deepseek-reasoner")


def deepseek(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """V4 defaults thinking on and then demands `reasoning_content` echoes, so the switch is always
    explicit; V3 takes no reasoning fields at all."""
    if not _deepseek_thinks(model) or _flat(model) == "deepseek-reasoner":
        return {}
    if reasoning is not None and reasoning.effort and reasoning.effort.strip().lower() in ("none", "false", "disabled"):
        return {"thinking": {"type": "disabled"}}
    return _toggle(reasoning, DEEPSEEK_V4, XHIGH_IS_MAX, always=True)


def deepseek_relay(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """DeepSeek models behind a relay that honors the same contract (OpenCode Go)."""
    return _toggle(reasoning, DEEPSEEK_V4, XHIGH_IS_MAX) if _deepseek_thinks(model) else {}


def kimi(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """K2 keeps replayed reasoning only with `thinking.keep: all`; K3 always keeps it."""
    body = _toggle(reasoning, KIMI_K3, KIMI_K3_OVERRIDES)
    thinking = body.get("thinking")
    if isinstance(thinking, dict) and thinking.get("type") == "enabled" and "k2" in model.lower():
        body["thinking"] = {**thinking, "keep": "all"}
    return body


def kimi_k2_relay(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    return {} if reasoning is None else _toggle(reasoning, KIMI_K2)


def actual(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """The relay takes `none` as a real level: it switches thinking off and is echoed."""
    if reasoning is None:
        return {}
    if reasoning.enabled and reasoning.requested == "none":
        return {"thinking": {"type": "disabled"}, "reasoning_effort": "none"}
    return _toggle(reasoning, ACTUAL, always=True)


_GLM_VERSION = re.compile(r"^glm-(\d+)(?:\.(\d+))?")
_GLM53 = ("glm-5.3", "glm-5-3", "glm-5p3")
_GLM52 = ("glm-5.2", "glm-5-2", "glm-5p2", *_GLM53)


def _glm52_effort(reasoning: Reasoning | None, model: str) -> str | None:
    effort = reasoning.requested if reasoning else None
    if effort is None or effort == "none":
        return None
    efforts, floor = (GLM53, "low") if any(t in model.lower() for t in _GLM53) else (GLM52, "high")
    clamped = clamp(effort, efforts, XHIGH_IS_MAX)
    return clamped if clamped in efforts else floor


def zai(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """GLM-4.5+ think by default; the switch goes only when the user said something. With thinking
    on, the server drops replayed reasoning unless `clear_thinking` is false. GLM-5.3 refuses off."""
    name = model.strip().lower()
    match = _GLM_VERSION.match(name)
    is_52 = any(token in name for token in _GLM52)
    if not is_52 and not (match and (int(match.group(1)), int(match.group(2) or 0)) >= (4, 5)):
        return {}
    body: dict[str, Any] = {}
    if reasoning is not None:
        enabled = reasoning.enabled
        if not enabled and any(token in name for token in _GLM53):
            enabled = True
            body["reasoning_effort"] = "low"
        body["thinking"] = {"type": "enabled", "clear_thinking": False} if enabled else {"type": "disabled"}
    if is_52 and (effort := _glm52_effort(reasoning, model)) is not None:
        body["reasoning_effort"] = effort
    return body


def glm52_relay(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    effort = reasoning.requested if reasoning else None
    if effort is None or effort == "none":
        return {}
    clamped = clamp(effort, GLM52, XHIGH_IS_MAX)
    return {"reasoning_effort": clamped if clamped in GLM52 else "high"}


def ox_alpha(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    if _flat(model) != "x-preview-f-free":
        return {}
    effort = reasoning.requested if reasoning else None
    clamped = clamp(None if effort == "none" else effort, OX_ALPHA, XHIGH_IS_MAX)
    return {"reasoning_effort": clamped} if clamped in OX_ALPHA else {}


def minimax_openai(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """M3/M4 on the global OpenAI-compatible host keep thinking inline unless split; a level only picks
    adaptive thinking. M4 and M3.1-Flash always think."""
    name = model.strip().lower().removeprefix("minimax/")
    if context.host != "api.minimax.io" or name not in ("minimax-m3", "minimax-m4", "minimax-m3.1-flash"):
        return {}
    body: dict[str, Any] = {"reasoning_split": True}
    if name == "minimax-m3" and reasoning is not None and not reasoning.enabled:
        body["thinking"] = {"type": "disabled"}
    elif reasoning is not None:
        body["thinking"] = {"type": "adaptive"}
    return body


_DASHSCOPE_PRESERVE = ("qwen3.6", "qwen3.7", "qwen3.8", "kimi-k2.6", "kimi-k2.7")


def dashscope(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Not a level: the switches that make DashScope keep replayed prior-turn reasoning."""
    name = model.strip().lower()
    if any(token in name for token in _DASHSCOPE_PRESERVE):
        return {"preserve_thinking": True}
    return {"clear_thinking": False} if name.startswith("glm-5") else {}


def ollama_cloud(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Gated on the model's `thinking` capability (Ollama's /api/show)."""
    if not context.supports_reasoning or reasoning is None:
        return {}
    if reasoning.off:
        return {"reasoning_effort": "none"}
    effort = reasoning.requested
    clamped = clamp(effort, OLLAMA_CLOUD, XHIGH_IS_MAX) if effort else None
    return {"reasoning_effort": clamped} if clamped in OLLAMA_CLOUD else {}


def nested(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """The generic OpenAI-compatible `reasoning` object: absent when unset."""
    if reasoning is None:
        return {}
    if not reasoning.enabled:
        return {"reasoning": {"enabled": False}}
    return {"reasoning": {"enabled": True, "effort": reasoning.effort or "medium"}}


def _setting(reasoning: Reasoning) -> dict[str, Any]:
    """A setting as the gateways that take it whole receive it."""
    return {"enabled": False} if not reasoning.enabled else {"enabled": True, "effort": reasoning.effort}


def ai_gateway(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    return {"reasoning": _setting(reasoning) if reasoning else {"enabled": True, "effort": "medium"}}


def nous(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """The Portal honors the whole setting; an off it cannot honor (reasoning-mandatory or unknown
    models) would 400, so it is omitted."""
    if not context.supports_reasoning:
        return {}
    if reasoning is None:
        return {"reasoning": {"enabled": True, "effort": "medium"}}
    return {} if not reasoning.enabled else {"reasoning": _setting(reasoning)}


_CLAUDE_REASONING_OPTIONAL = (
    "claude-3", "claude-opus-4-0", "claude-opus-4.0", "claude-opus-4-1", "claude-opus-4.1", "claude-sonnet-4-0",
    "claude-sonnet-4.0", "claude-opus-4-2025", "claude-sonnet-4-2025", "claude-opus-4-5", "claude-opus-4.5",
    "claude-sonnet-4-5", "claude-sonnet-4.5", "claude-haiku-4-5", "claude-haiku-4.5",
)


def claude_reasoning_mandatory(model: str) -> bool:
    """Claude 4.6 and later (and unknown Claude names) think adaptively and refuse any disable form."""
    name = model.lower()
    if not name.startswith(("anthropic/", "claude")) and "claude" not in name:
        return False
    return not any(token in name for token in _CLAUDE_REASONING_OPTIONAL)


def openrouter(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Mandatory-reasoning Claude ignores `reasoning` and a disable form 400s; the level reaches
    Anthropic's effort through `verbosity` instead."""
    if not context.supports_reasoning:
        return {}
    if claude_reasoning_mandatory(model):
        effort = reasoning.effort if reasoning else None
        if reasoning is not None and reasoning.enabled and effort and effort != "none":
            return {"verbosity": effort}
        return {}
    if reasoning is None:
        return {"reasoning": {"enabled": True, "effort": "medium"}}
    return {"reasoning": _setting(reasoning)}


def legacy_nested(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """An endpoint known only by its host (no provider named) that takes the `reasoning` object."""
    if not context.supports_reasoning:
        return {}
    effort = (reasoning.effort if reasoning and reasoning.effort else None) or "medium"
    off = (reasoning is not None and not reasoning.enabled) or effort == "none"
    return {"reasoning": {"enabled": not off, "effort": "none" if off else effort}}


def kimi_host(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Moonshot reached by URL alone: the switch always, a level unless off (K3 defaults high)."""
    off = reasoning is not None and not reasoning.enabled
    body: dict[str, Any] = {"thinking": {"type": "disabled" if off else "enabled"}}
    if not off:
        effort = reasoning.requested if reasoning else None
        k3 = re.search(r"(?:^|[^a-z0-9])k3(?:[^a-z0-9]|$)", _flat(model)) is not None
        body["reasoning_effort"] = ("high" if k3 else "medium") if effort is None else clamp(
            effort, KIMI_K3 if k3 else KIMI_K2, KIMI_K3_OVERRIDES if k3 else None)
    return body


def tokenhub_host(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    if reasoning is not None and not reasoning.enabled:
        return {}
    effort = reasoning.requested if reasoning else None
    return {"reasoning_effort": "high" if effort is None else clamp(effort, LOW_MEDIUM_HIGH) or "high"}


GEMINI_MAX_OUTPUT = 65535
GEMINI4_LEVELS = ("low", "medium", "high")
_GEMINI_HIGH = ("high", "xhigh", "max", "ultra")


def gemini_version(name: str) -> tuple[int, int]:
    match = re.match(r"gemini-(\d+)(?:\.(\d+))?", name)
    return (int(match.group(1)), int(match.group(2) or 0)) if match else (0, 0)


def gemini_thinking(reasoning: Reasoning | None, model: str) -> dict[str, Any] | None:
    """Gemini's `thinkingConfig` for a setting, or None (unset, or not a Gemini model: Gemma 400s on
    the field). Gemini 3+ steer by level, 2.5 by budget; Gemini 4 always thinks."""
    name = model.strip().lower()
    for prefix in ("google/", "gemini/"):
        name = name.removeprefix(prefix)
    if reasoning is None or not name.startswith("gemini"):
        return None
    effort = (reasoning.effort or "medium").strip().lower() or "medium"
    disabled = not reasoning.enabled or effort == "none"
    if name.startswith("gemini-4"):
        level = "low" if disabled else clamp(effort, GEMINI4_LEVELS)
        config = {"includeThoughts": not disabled,
                  "thinkingLevel": level if level in GEMINI4_LEVELS else "medium"}
        lift = name.startswith(("gemini-4-hydrogen", "gemini-4-neon")) and effort in LADDER and \
            LADDER.index(effort) >= LADDER.index("xhigh")
        return {**config, "thinkingLevel": "xhigh"} if lift and config["thinkingLevel"] == "high" else config
    by_level = (name.startswith("gemini-") and name.endswith("-latest")) or gemini_version(name) >= (3, 0)
    if disabled:
        if name.startswith("gemini-2.5-"):
            return {"includeThoughts": False, "thinkingBudget": 0}
        return {"includeThoughts": False, "thinkingLevel": "low"} if by_level else {"includeThoughts": False}
    config: dict[str, Any] = {"includeThoughts": True}
    if name.startswith("gemini-2.5-") or not by_level:
        return config
    if effort not in ("minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
        effort = "medium"
    if "pro" in name:
        config["thinkingLevel"] = "high" if effort in _GEMINI_HIGH else "low"
    else:
        config["thinkingLevel"] = "low" if effort in ("minimal", "low") else "high" if effort in _GEMINI_HIGH \
            else "medium"
    return config


def gemini_needs_headroom(config: Mapping[str, Any] | None) -> bool:
    """Thought tokens bill against the output cap: raise it unless thoughts are hidden."""
    if not config or config.get("includeThoughts") is False:
        return False
    budget = config.get("thinkingBudget")
    return not (isinstance(budget, int) and budget <= 0 and "thinkingLevel" not in config)


def _snake(config: Mapping[str, Any]) -> dict[str, Any]:
    names = {"includeThoughts": "include_thoughts", "thinkingLevel": "thinking_level",
             "thinkingBudget": "thinking_budget"}
    return {names[key]: value for key, value in config.items() if key in names}


def gemini(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """AI Studio: the native REST shape, or nested `google` options on its `/openai` surface."""
    config = gemini_thinking(reasoning, model)
    if not config:
        return {}
    if context.path.rstrip("/").endswith("/openai"):
        return {"extra_body": {"google": {"thinking_config": _snake(config)}}}
    return {"thinking_config": config}


def gemini_openai_nested(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Vertex AI's OpenAI-compatible endpoint takes Gemini options nested under `google`."""
    config = gemini_thinking(reasoning, model)
    return {"extra_body": {"google": {"thinking_config": _snake(config)}}} if config else {}


def lmstudio(reasoning: Reasoning | None, model: str, context: Context) -> dict[str, Any]:
    """Gated on the options the model publishes (LM Studio's /api/v1/models); a side task, which
    has no probe, sends the generic object."""
    if context.auxiliary:
        return nested(reasoning, model, context)
    return {}


_OPENROUTER_REASONING_PREFIXES = ("deepseek/", "anthropic/", "openai/", "x-ai/", "google/gemini-2", "google/gemma-4",
                                  "qwen/qwen3", "tencent/hy", "xiaomi/")


def supports_reasoning(gate: str, model: str) -> bool:
    """Whether a reasoning field is safe to send: some routes 400 on one. `probe` routes answer from
    a cached capability probe, never a request before the first chat request (none cached: no)."""
    if gate == "always":
        return True
    if gate == "openrouter_catalog":
        return model.lower().startswith(_OPENROUTER_REASONING_PREFIXES)
    return False


DIALECTS: Mapping[str, Dialect] = {
    "gemini": gemini, "gemini_openai_nested": gemini_openai_nested, "lmstudio": lmstudio,
    "none": nothing, "custom": custom, "passthrough": passthrough, "deepinfra": deepinfra, "nebius": nebius,
    "upstage": upstage, "tokenhub": tokenhub, "deepseek": deepseek, "deepseek_relay": deepseek_relay,
    "kimi": kimi, "kimi_k2_relay": kimi_k2_relay, "actual": actual, "zai": zai, "glm52_relay": glm52_relay,
    "ox_alpha": ox_alpha, "minimax_openai": minimax_openai, "dashscope": dashscope, "ollama_cloud": ollama_cloud,
    "nested": nested, "ai_gateway": ai_gateway, "nous": nous, "openrouter": openrouter,
    "legacy_nested": legacy_nested, "kimi_host": kimi_host, "tokenhub_host": tokenhub_host,
}


# Responses wire vocabularies ---------------------------------------------------------------------
# OpenAI's own Responses origins (api.openai.com, the ChatGPT Codex backend) validate the level per
# model generation; xAI per Grok generation. Both reject `minimal`, which clamps to `low`.

CODEX_GPT56 = ("none", "low", "medium", "high", "xhigh", "max")
CODEX_LEGACY = ("none", "low", "medium", "high", "xhigh")
CODEX_ASTRA = ("low", "medium", "high", "xhigh", "max")  # no off switch: `none` and `minimal` 400
ASTRA_MODELS = frozenset({"gpt-6-astra", "gpt-6-astra-900k"})
GPT62_MODELS = frozenset({"gpt-6.2-astra", "gpt-6.2-sol"})
GPT6_TIER_PREFIXES = ("gpt-6-sol", "gpt-6-luna")
NO_OFF_TIER_PREFIXES = ("gpt-6.1-sol",)
DAYBREAK_MODELS = frozenset({"gpt-daybreak-blue-latest", "gpt-daybreak-blue-latest-900k"})
XAI_GROK46 = ("low", "medium", "high", "xhigh")
XAI_LEGACY = ("low", "medium", "high")
# Grok models that take a level at all; any other Grok 400s on `reasoning.effort`.
GROK_EFFORT_PREFIXES = ("grok-3-mini", "grok-4.20-multi-agent", "grok-4.3", "grok-4.5", "grok-4.6")
# api.openai.com families that read `reasoning.context: all_turns`; o-series and gpt-5.1..5.3 400 on it.
ALL_TURNS_FAMILIES = ("gpt-5.4", "gpt-5.5", "gpt-5.6", "gpt-6")
# Chat-era OpenAI families that 400 on any `reasoning` field (`ft:<base>:...` inherits its base).
_OPENAI_NO_REASONING = re.compile(r"^(?:ft:)?(?:gpt-3\.5|gpt-4(?![0-9])|chatgpt-)")


def is_astra(model: str) -> bool:
    return _flat(model) in ASTRA_MODELS


def is_gpt62(model: str) -> bool:
    return _flat(model).removesuffix("-900k") in GPT62_MODELS


def codex_efforts(model: str) -> tuple[str, ...]:
    """The levels an OpenAI or Codex Responses model accepts: `max` from gpt-5.6 and the gpt-6 tiers on."""
    flat = _flat(model)
    if is_astra(model) or is_gpt62(model) or flat.startswith(NO_OFF_TIER_PREFIXES):
        return CODEX_ASTRA
    if "gpt-5.6" in flat or flat.startswith(GPT6_TIER_PREFIXES) or flat in DAYBREAK_MODELS:
        return CODEX_GPT56
    return CODEX_LEGACY


def grok_efforts(model: str) -> tuple[str, ...]:
    name = _flat(model).replace("_", "-")
    return XAI_GROK46 if name == "grok-4.6" or name.startswith("grok-4.6-") else XAI_LEGACY


def grok_takes_effort(model: str) -> bool:
    return _flat(model).startswith(GROK_EFFORT_PREFIXES)


def openai_rejects_reasoning(model: str) -> bool:
    return _OPENAI_NO_REASONING.match(_flat(model)) is not None


def all_turns_family(model: str) -> str | None:
    """The family of *model* that renders replayed reasoning from earlier turns, if any."""
    name = model.strip().lower()
    return next((f for f in ALL_TURNS_FAMILIES if name == f or name.startswith((f + "-", f + "."))), None)


def responses_vocabulary(model: str, *, codex: bool, openai_origin: bool, official: bool) -> tuple[str, ...]:
    """The levels a Responses route accepts; empty when the model takes no reasoning field at all."""
    if not codex and openai_origin and openai_rejects_reasoning(model):
        return ()
    if is_astra(model) and not (codex or official):
        return CODEX_LEGACY  # Astra's ladder is OpenAI's own; a relay serving the id keeps the old one
    return codex_efforts(model)


def responses_reasoning(reasoning: Reasoning | None, model: str, supported: tuple[str, ...], *, xai: bool,
                        all_turns: bool, include: list[str]) -> dict[str, Any]:
    """`reasoning` and `include` for the conversation: unset is `medium`, clamped (never raised) onto
    *supported*. Off goes out as `effort: none` where the vocabulary has it, since an omitted field
    leaves the model's default effort on; xAI has no off level, so off sends nothing there."""
    enabled = reasoning is None or reasoning.enabled
    effort = reasoning.effort if reasoning is not None and reasoning.enabled and reasoning.effort else "medium"
    if not supported:
        enabled, effort = False, ""
    elif not enabled:
        effort = "none" if "none" in supported else ""
    else:
        effort = clamp(effort, supported) or effort
    if xai:
        if not enabled:
            return {}
        return {"include": include, **({"reasoning": {"effort": effort}} if grok_takes_effort(model) else {})}
    if enabled:
        # Without `all_turns` gpt-5.4+ drops the reasoning replayed from earlier user turns.
        return {"reasoning": {"effort": effort, "summary": "auto", **({"context": "all_turns"} if all_turns else {})},
                "include": include}
    return {"include": [], **({"reasoning": {"effort": "none"}} if effort == "none" else {})}


def side_task_reasoning(reasoning: Reasoning | None, supported: tuple[str, ...], *, xai: bool) -> dict[str, Any]:
    """A side task states its reasoning or sends none."""
    if reasoning is None:
        return {}
    if supported and reasoning.enabled:
        return {"reasoning": {"effort": clamp(reasoning.effort or "medium", supported), "summary": "auto"},
                "include": ["reasoning.encrypted_content"]}
    return {"reasoning": {"effort": "none"}} if "none" in supported and not xai else {}
