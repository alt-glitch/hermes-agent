"""Config to `Route`: the one resolver for the main model (and, later, auxiliary tasks, fallback
and subagents, which pass their own section of the same shape).

A provider is a row in `PROVIDERS`; this slice carries `custom` (any OpenAI-compatible
endpoint). A provider without a row raises `RouteError(UNSUPPORTED)` before any request, so a
caller can say plainly that the provider is not served yet.
"""
from __future__ import annotations

import enum
import ipaddress
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.endpoint import Endpoint, ProviderId
from hermes.model.types import ApiMode, Route, Secret

EFFORT_LADDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
OPENAI_COMPAT_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
NO_KEY = "no-key-required"


class RouteProblem(enum.Enum):
    UNSUPPORTED = "unsupported"        # no row for this provider in the new tree yet
    MISSING = "missing"                # the config lacks a value the provider needs


class RouteError(Exception):
    def __init__(self, problem: RouteProblem, message: str) -> None:
        super().__init__(message)
        self.problem = problem


@dataclass(frozen=True, slots=True)
class Reasoning:
    """`agent.reasoning_effort` parsed: off, a level, or unset (None)."""

    enabled: bool
    effort: str | None


@dataclass(frozen=True, slots=True)
class ProviderRow:
    id: str
    api_mode: ApiMode
    base_url: str                                   # "" = the user must configure it
    key: Callable[[Endpoint, Mapping[str, str]], str]
    effort: Callable[[Reasoning | None, str, Endpoint], str | None]   # the wire reasoning_effort


def parse_reasoning(raw: Any) -> Reasoning | None:
    """`agent.reasoning_effort` as users write it: false/none/disabled turn it off, a ladder word is a
    level, a dict passes its level through verbatim, anything else is unset."""
    if raw is None or raw is True:
        return None
    if isinstance(raw, dict):
        if raw.get("enabled", True) is False:
            return Reasoning(False, None)
        level = str(raw.get("effort") or "").strip()
        return Reasoning(True, level) if level else None
    word = str(raw).strip().lower()
    if word in {"none", "false", "disabled"}:
        return Reasoning(False, None)
    return Reasoning(True, word) if word in EFFORT_LADDER[1:] else None


def clamp_effort(effort: str, supported: tuple[str, ...]) -> str:
    """Verbatim when supported or not a ladder word; else the nearest weaker supported level
    (never "none"), else the weakest supported one. A clamp never escalates cost."""
    if effort in supported or effort not in EFFORT_LADDER:
        return effort
    candidates = [level for level in supported if level != "none"]
    weaker = [level for level in candidates if EFFORT_LADDER.index(level) < EFFORT_LADDER.index(effort)]
    return max(weaker, key=EFFORT_LADDER.index) if weaker else min(candidates, key=EFFORT_LADDER.index)


def _host_matches(endpoint: Endpoint, domain: str) -> bool:
    host = endpoint.host
    return host == domain or host.endswith("." + domain)


def _host_vendor_key(endpoint: Endpoint, environ: Mapping[str, str]) -> str:
    """`<VENDOR>_API_KEY` from the registrable label (`api.deepseek.com` -> DEEPSEEK). Lookalike
    hosts yield the attacker's label, so a real vendor key never leaves for them."""
    host = endpoint.host
    try:
        ipaddress.ip_address(host.strip("[]"))
        return ""
    except ValueError:
        pass
    labels = [label for label in host.split(".") if label]
    while labels and labels[0] in ("api", "www"):
        labels.pop(0)
    if len(labels) < 2 or host == "localhost":
        return ""
    vendor = "".join(ch if ch.isalnum() else "_" for ch in labels[-2]).upper()
    if not vendor[:1].isalpha() or vendor in ("OPENAI", "OPENROUTER", "OLLAMA"):
        return ""
    return environ.get(f"{vendor}_API_KEY", "").strip()


def _custom_key(endpoint: Endpoint, environ: Mapping[str, str]) -> str:
    """Env keys only go to the hosts they were issued for (GHSA-76xc-57q6-vm5m): OPENAI_API_KEY to
    OpenAI hosts or exactly the OPENAI_BASE_URL it is paired with, OPENROUTER_API_KEY to
    openrouter.ai, else the host-derived vendor key."""
    paired = environ.get("OPENAI_BASE_URL", "").strip()
    openai_ok = (_host_matches(endpoint, "openai.com") or _host_matches(endpoint, "openai.azure.com")
                 or (bool(paired) and _same_endpoint(paired, endpoint)))
    for candidate in (environ.get("OPENAI_API_KEY", "") if openai_ok else "",
                      environ.get("OPENROUTER_API_KEY", "") if _host_matches(endpoint, "openrouter.ai") else "",
                      _host_vendor_key(endpoint, environ)):
        if candidate.strip():
            return candidate.strip()
    return NO_KEY


def _same_endpoint(text: str, endpoint: Endpoint) -> bool:
    try:
        return Endpoint.parse(text) == endpoint
    except ValueError:
        return False


def _custom_effort(reasoning: Reasoning | None, model: str, endpoint: Endpoint) -> str | None:
    """Unset means medium (a relay's own default can be its most expensive level); off is "none",
    except for models that always think and refuse it."""
    if reasoning is None:
        reasoning = Reasoning(True, "medium")
    if not reasoning.enabled or reasoning.effort == "none":
        return "low" if model.strip().lower().rsplit("/", 1)[-1] in {"minimax-m4", "minimax-m3.1-flash"} else "none"
    if _host_matches(endpoint, "api.groq.com"):
        return "default"
    return clamp_effort(reasoning.effort or "medium", OPENAI_COMPAT_EFFORTS)


PROVIDERS: Mapping[str, ProviderRow] = {
    "custom": ProviderRow("custom", ApiMode.CHAT, "", _custom_key, _custom_effort),
}


def resolve(model_section: Any, agent_section: Mapping[str, Any], environ: Mapping[str, str]) -> Route:
    """`model_section` is config `model` (a string names the model alone); `environ` is the
    process environment with the home's `.env` applied."""
    section = model_section if isinstance(model_section, dict) else {"default": model_section}
    provider = str(ProviderId.parse(str(section.get("provider") or "auto")))
    row = PROVIDERS.get(provider)
    if row is None:
        raise RouteError(RouteProblem.UNSUPPORTED, f"provider {provider!r} is not served by the new core yet")
    model = str(section.get("default") or section.get("model") or "").strip()
    base_url = str(section.get("base_url") or row.base_url).strip()
    if not model or not base_url:
        raise RouteError(RouteProblem.MISSING, f"provider {provider!r} needs model.default and model.base_url")
    endpoint = Endpoint.parse(base_url)
    key = str(section.get("api_key") or "").strip() or row.key(endpoint, environ)
    effort = row.effort(parse_reasoning(agent_section.get("reasoning_effort")), model, endpoint)
    return Route(provider=row.id, model=model, endpoint=endpoint, api_mode=row.api_mode, api_key=Secret(key),
                 reasoning_effort=effort)
