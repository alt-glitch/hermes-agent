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


def truncated(route: Route, *, partial: bool) -> str:
    return closed(_format(_copy()["site"]["truncated"], {"model": route.model}), partial)


def closed(text: str, partial: bool) -> str:
    """*text* followed by the boundary notice of a turn that did not complete."""
    notice = _copy()["notice"]["partial" if partial else "failed"]
    return f"{text.strip()}\n\n{notice}" if text.strip() else notice


def _format(template: str, fields: Mapping[str, Any]) -> str:
    return template.format_map(_Blank(fields))


class _Blank(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return ""
