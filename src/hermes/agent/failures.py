"""What the user is told when a turn ends without an answer, in `main`'s words (`failures.toml`).

The text says what happened and what to do; the provider's own words follow on a "Provider said:"
line, and the turn's boundary notice closes it: "not processed" when nothing ran, the partial
notice when a tool call may already have had effects.
"""

import functools
import time
import tomllib
from collections.abc import Mapping
from importlib import resources
from typing import Any

from hermes.core import units
from hermes.core.units import Seconds
from hermes.model import Action, Classified, Finish, Reason, Route

_AUTH = frozenset({Reason.auth, Reason.auth_permanent})


@functools.cache
def _copy() -> Mapping[str, Mapping[str, str]]:
    return tomllib.loads(resources.files("hermes.agent").joinpath("failures.toml").read_text(encoding="utf-8"))


def label(route: Route) -> str:
    """The provider as `main` names it in chat copy: its label, a plugin provider's own (`[[provider]] label`,
    main's profile display_name), else its id."""
    provider = route.provider or "custom"
    named = route.quirks.display if route.quirks.transport is not None else ""
    return _copy()["labels"].get(provider) or named or provider


def model_error(classified: Classified, route: Route, *, attempts: int, partial: bool, home: str) -> str:
    """A model call that failed for good: rejected, or retried *attempts* times in vain."""
    copy, fields = _copy(), {"label": label(route), "model": route.model, "home": home, "attempts": attempts,
                             "relogin": _relogin(route.provider)}
    reason = classified.reason
    summary = classified.said or (f"HTTP {classified.status}: {classified.message[:300]}" if classified.status
                                  else classified.message)
    if classified.usage_window:
        return closed(classified.message, partial)
    if reason is Reason.billing:
        return closed(f"Billing or credits exhausted: {summary}\n\n{billing_guidance(route)}"
                      f"{_limit_reset(classified)}", partial)
    if reason in (Reason.context_overflow, Reason.payload_too_large, Reason.long_context_tier):
        return closed(_format(copy["site"]["context_overflow"], fields), partial)
    if classified.action is Action.RETRY:
        exhausted = copy["exhausted"]
        first = attempts == 1 and reason in (Reason.rate_limit, Reason.upstream_rate_limit)
        lead = exhausted["first_rate_limit"] if first else exhausted.get(reason.value, exhausted["default"])
        window = classified.window_at - time.time() if classified.window_at is not None else None
        # A usage window the refusal named is not "wait a minute" (`main` #89401).
        named = window is not None and (window >= 120 or (first and window > 0))
        situation = _format(exhausted["window"], {"window": _reset_window(units.seconds(window))}) if named and window \
            else exhausted["situation"]
        body = f"{_format(lead, fields)} — {situation}{exhausted['closing']}"
    else:
        rejected = copy["rejected"]
        key = ("auth_oauth" if _signed_in(route) else "auth_api_key") if reason in _AUTH else reason.value
        body = _format(rejected.get(key, rejected["default"]), fields)
    text = f"{body}\n\nProvider said: {summary}" if summary else body
    return closed(text + _limit_reset(classified), partial)


_LIMITS = frozenset({Reason.rate_limit, Reason.upstream_rate_limit, Reason.billing})


def _limit_reset(classified: Classified, now: float | None = None) -> str:
    """When the provider says a limit lifts, as `main` adds it to the failure (#98852): local wall time
    and the wait, "" for any other failure or a time already past."""
    if classified.reason not in _LIMITS or classified.resets_at is None:
        return ""
    remaining = int(classified.resets_at - (time.time() if now is None else now))
    if remaining <= 0:
        return ""
    hours, minutes = divmod((remaining + 59) // 60, 60)
    wait = f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"
    try:
        at = time.strftime("%H:%M", time.localtime(classified.resets_at))
    except (OverflowError, OSError, ValueError):  # an instant past what the clock can show
        return ""
    return _format(_copy()["site"]["limit_resets"], {"at": at, "wait": wait})


def _reset_window(seconds: Seconds) -> str:
    """`~9h`, `~45 min`: a usage window rounded up."""
    whole = int(seconds)
    return f"~{-(-whole // 3600)}h" if whole >= 3600 else f"~{-(-whole // 60)} min"


def _signed_in(route: Route) -> bool:
    """The refused credential is a sign-in (`main`'s `auth_kind`): the live credential is an OAuth
    grant, or the provider is one a user signs in to."""
    grant = route.credential is not None and route.credential.grant is not None
    return grant or route.quirks.auth.startswith("oauth")


def _relogin(provider: str) -> str:
    """The command that signs in again (`main`'s `oauth_relogin_command`): Nous through `hermes portal`;
    Qwen OAuth is discontinued, so `hermes model` picks a replacement."""
    named = {"nous": "hermes portal", "qwen-oauth": "hermes model"}
    return named.get(provider, f"hermes auth add {provider} --type oauth")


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


def internal_error(error: BaseException) -> str:
    """A turn stopped by an error of the agent's own (`main`'s `local_processing_error`), its first line as the
    details (`short_detail`, 200 characters)."""
    lines = (str(error) or type(error).__name__).strip().splitlines()
    first = lines[0] if lines else type(error).__name__
    detail = first if len(first) <= 200 else first[:199] + "\u2026"
    return _format(_copy()["site"]["local_processing_error"], {"detail": detail})


def truncated(route: Route, *, partial: bool) -> str:
    return closed(_format(_copy()["site"]["truncated"], {"model": route.model}), partial)


def repetition(finish: Finish) -> tuple[str, str]:
    """The diagnostic and the user notice for a discarded reply, in the original wording."""
    if finish is Finish.REPETITION:
        refusal = " and the stream was cut mid-loop; discarding the"
        outcome = "so the stream was stopped instead of running on. The partial response was discarded."
    elif finish is Finish.LENGTH:
        refusal = " and was truncated mid-loop; refusing to continue a"
        outcome = "so continuing would only produce more repeated text. The partial response was discarded."
    else:
        refusal = "; refusing to return a"
        outcome = "so the repeated output was discarded."
    return (f"Model output entered a repetition loop{refusal} degenerate response.",
            "⚠️ **Response Stopped — Repetition Detected**\n\nThe model fell into a repetition loop while "
            f"writing this response, {outcome}\n\n→ Switch to a different model with `/model`\n"
            "→ Or resend your message (your conversation history is preserved)")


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


def only_explainer(reply: str) -> bool:
    """A complete host-generated notification. A quote or a longer report is still an answer."""
    phrases = _copy()["explainer"]
    text = reply.strip()
    if not text.startswith(phrases["prefix"]):
        return False
    body = text.removeprefix(phrases["prefix"])
    for key, template in phrases.items():
        if key in ("prefix", "the_model"):
            continue
        before, slot, after = template.partition("{model}")
        if body == template or (slot and body.startswith(before) and body.endswith(after)
                                and len(body) > len(before) + len(after) and "\n" not in body):
            return True
    return False


def closed(text: str, partial: bool) -> str:
    """*text* followed by the boundary notice of a turn that did not complete."""
    notice = _copy()["notice"]["partial" if partial else "failed"]
    return f"{text.strip()}\n\n{notice}" if text.strip() else notice


def _format(template: str, fields: Mapping[str, Any]) -> str:
    return template.format_map(_Blank(fields))


class _Blank(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return ""
