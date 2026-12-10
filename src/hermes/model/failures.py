"""What the user is told when a model call is given up (the ABORT step's words), from `failures.toml`.

Retryable reasons whose attempts ran out say how often the provider was tried and what to do next;
a refusal no retry can change (a key, a missing model, a policy) says why and where to fix it. Both
end with the provider's own words, `Provider said: HTTP <status>: <message>`.
"""
from __future__ import annotations

import functools
import tomllib
from importlib import resources
from typing import Any

from hermes.model.credentials import CredentialKind
from hermes.model.errors import ModelError, Reason
from hermes.model.recovery import RETRYABLE_CLIENT_REASONS, RETRYABLE_REASONS
from hermes.model.types import Route

AUTH_REASONS = frozenset({Reason.auth, Reason.auth_permanent})


@functools.cache
def _copy() -> dict[str, Any]:
    return tomllib.loads(resources.files("hermes.model").joinpath("failures.toml").read_text(encoding="utf-8"))


def summary(error: ModelError) -> str:
    found = error.classified
    message = found.message.strip() or found.reason.value
    return f"HTTP {found.status}: {message}" if found.status else message


def reset_window(seconds: float) -> str:
    """`~9h` / `~45 min`, rounded up."""
    whole = int(seconds)
    return f"~{-(-whole // 3600)}h" if whole >= 3600 else f"~{-(-whole // 60)} min"


def failure_text(error: ModelError, *, home: str = "~/.hermes", profile: str = "") -> str:
    """The chat text for a call given up on *error*'s route. *home* is HERMES_HOME as shown to the
    user; *profile* the active named profile (its sign-in command names it)."""
    copy, found, route = _copy(), error.classified, error.route
    label = (route.quirks.display or route.provider) if route is not None else "The provider"
    model = route.model if route is not None else ""
    said = f"\n\nProvider said: {summary(error)}"
    if found.reason is Reason.billing:
        return copy["billing"].format(summary=summary(error)) + "\n\n" + _billing_guidance(copy, route)
    if found.reason in AUTH_REASONS:
        kind = "oauth" if _signed_in(error) else "api_key"
        relogin = _relogin(route.provider if route is not None else "", profile)
        return copy["auth"][kind].format(label=label, relogin=relogin) + said
    if found.reason in RETRYABLE_REASONS or found.reason in RETRYABLE_CLIENT_REASONS:
        return _exhausted(copy, found.reason, label, error.attempts, found.retry_after) + said
    table = copy["rejected"]
    body = table.get(found.reason.value, table["default"]).format(label=label, model=model, home=home,
                                                                  prefix_hint="", relogin="")
    return ("⚠️ " if found.reason is Reason.content_policy_blocked else "") + body + said


def _billing_guidance(copy: dict[str, Any], route: Route | None) -> str:
    """Where to pay: the provider's billing page, by its id, else by its host."""
    provider = route.provider if route is not None else ""
    host = route.endpoint.host if route is not None else ""
    links = copy["billing_links"]
    found = links.get(provider) or next((v for v in links.values()
                                         if any(host == h or host.endswith("." + h) for h in v[2:])), None)
    label = found[0] if found else provider.replace("_", " ").replace("-", " ").strip().title() or "your provider"
    model = (route.model if route is not None else "") or "the selected model"
    lines = [f"{label} reported that billing, credits, or account entitlement is exhausted for {model}.",
             "Add credits or update billing with that provider, then retry."]
    if found:
        lines.append(f"{label} billing: {found[1]}")
    lines.append("You can switch providers temporarily with /model <model> --provider <provider>.")
    return "\n".join(lines)


def _exhausted(copy: dict[str, Any], reason: Reason, label: str, attempts: int, reset: float | None) -> str:
    first = attempts == 1 and reason.value in copy["exhausted_first_attempt"]
    leads = copy["exhausted_first_attempt"] if first else copy["exhausted"]
    lead = leads.get(reason.value, copy["exhausted"]["default"]).format(label=label, attempts=attempts)
    if reset is not None and (reset >= 120 or (first and reset > 0)):
        situation = (f"its usage limit resets in {reset_window(reset)}. "
                     "Send /retry after that, or switch models with /model.")
    else:
        situation = f"it looks temporarily unavailable. {copy['next_steps_retry']}"
    return f"{lead} — {situation} {copy['backup_hint']}"


def _signed_in(error: ModelError) -> bool:
    route = error.route
    if route is None:
        return False
    credential = route.credential
    return (credential is not None and (credential.kind is CredentialKind.OAUTH or credential.grant is not None)) \
        or route.quirks.auth.startswith("oauth")


def _relogin(provider: str, profile: str) -> str:
    selector = f"-p {profile} " if profile and profile != "default" else ""
    if provider == "nous":
        return f"hermes {selector}portal"
    if provider == "qwen-oauth":
        return f"hermes {selector}model"
    return f"hermes {selector}auth add {provider} --type oauth"
