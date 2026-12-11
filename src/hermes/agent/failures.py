"""What the user is told when a turn ends without an answer, in `main`'s words (`failures.toml`).

The text says what happened and what to do; the provider's own words follow on a "Provider said:"
line, and the turn's boundary notice closes it: "not processed" when nothing ran, the partial
notice when a tool call may already have had effects.
"""
from __future__ import annotations

import functools
import tomllib
from collections.abc import Mapping
from importlib import resources
from typing import Any

from hermes.model import Action, Classified, Reason, Route

_AUTH = frozenset({Reason.auth, Reason.auth_permanent})


@functools.cache
def _copy() -> Mapping[str, Mapping[str, str]]:
    return tomllib.loads(resources.files("hermes.agent").joinpath("failures.toml").read_text(encoding="utf-8"))


def label(route: Route) -> str:
    """The provider as `main` names it in chat copy: its label, else its id."""
    provider = route.provider or "custom"
    return _copy()["labels"].get(provider, provider)


def model_error(classified: Classified, route: Route, *, attempts: int, partial: bool, home: str) -> str:
    """A model call that failed for good: rejected, or retried *attempts* times in vain."""
    copy, fields = _copy(), {"label": label(route), "model": route.model, "home": home, "attempts": attempts,
                             "relogin": f"hermes auth add {route.provider} --type oauth"}
    reason = classified.reason
    summary = f"HTTP {classified.status}: {classified.message[:300]}" if classified.status else classified.message
    if reason is Reason.billing:
        return closed(f"Billing or credits exhausted: {summary}\n\n{billing_guidance(route)}", partial)
    if reason in (Reason.context_overflow, Reason.payload_too_large, Reason.long_context_tier):
        return closed(_format(copy["site"]["context_overflow"], fields), partial)
    if classified.action is Action.RETRY:
        exhausted = copy["exhausted"]
        first = attempts == 1 and reason in (Reason.rate_limit, Reason.upstream_rate_limit)
        lead = exhausted["first_rate_limit"] if first else exhausted.get(reason.value, exhausted["default"])
        body = f"{_format(lead, fields)} — {exhausted['situation']}{exhausted['closing']}"
    else:
        rejected = copy["rejected"]
        key = ("auth_oauth" if route.quirks.auth == "oauth" else "auth_api_key") if reason in _AUTH else reason.value
        body = _format(rejected.get(key, rejected["default"]), fields)
    return closed(f"{body}\n\nProvider said: {summary}" if summary else body, partial)


def billing_guidance(route: Route) -> str:
    """Where to pay (`main`'s agent/billing_links.py): the provider's page, by id, else by host."""
    links, host = _copy()["billing_links"], route.endpoint.host
    found = links.get(route.provider) or next(
        (v for v in links.values() if any(host == h or host.endswith("." + h) for h in v[2:])), None)
    name = found[0] if found else route.provider.replace("_", " ").replace("-", " ").strip().title() or "your provider"
    lines = [f"{name} reported that billing, credits, or account entitlement is exhausted for "
             f"{route.model or 'the selected model'}.", "Add credits or update billing with that provider, then retry."]
    if found:
        lines.append(f"{name} billing: {found[1]}")
    lines.append("You can switch providers temporarily with /model <model> --provider <provider>.")
    return "\n".join(lines)


def truncated(route: Route, *, partial: bool) -> str:
    return closed(_format(_copy()["site"]["truncated"], {"model": route.model}), partial)


# `main`'s parameterised exit reasons ("max_iterations_reached(3/3)"), matched by prefix.
_PREFIXED = ("interrupted_during_api_call", "max_iterations_reached", "error_near_max_iterations",
             "repeated_outer_errors")
_SENTENCE_END = frozenset(".!?\u3002\uff01\uff1f`)")  # and the full-width stop, exclamation and question marks


def explained(text: str, exit_reason: str, model: str) -> str:
    """`main`'s turn-completion explainer: a reply that is empty, or a short fragment (24 characters
    at most, no closing punctuation) of a turn that did not end in a text response, gets one line
    saying why (the fragment kept above it). Any other reply, and an unknown reason, is unchanged."""
    stripped = text.strip()
    empty = stripped in ("", "(empty)")
    fragment = (not empty and not exit_reason.startswith("text_response")
                and exit_reason != "fallback_prior_turn_content" and len(stripped) <= 24
                and stripped[-1:] not in _SENTENCE_END)
    if not (empty or fragment or exit_reason == "partial_stream_recovery") or not exit_reason \
            or exit_reason.startswith("text_response"):
        return text
    copy = _copy()["explainer"]
    key = exit_reason if exit_reason in copy else next((p for p in _PREFIXED if exit_reason.startswith(p)), None)
    if key is None or key in ("prefix", "the_model"):
        return text
    line = copy["prefix"] + _format(copy[key], {"model": model or copy["the_model"]})
    return line if empty else f"{stripped}\n\n{line}"


def closed(text: str, partial: bool) -> str:
    """*text* followed by the boundary notice of a turn that did not complete."""
    notice = _copy()["notice"]["partial" if partial else "failed"]
    return f"{text.strip()}\n\n{notice}" if text.strip() else notice


def _format(template: str, fields: Mapping[str, Any]) -> str:
    return template.format_map(_Blank(fields))


class _Blank(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return ""
