"""The provider's transport for Hermes' plugin API 1.1 (`[[provider]] transport = "provider:stream"`).

Hermes hands one `ProviderCall`; it becomes the chat-completions request `directsdk.Client` has always
taken (the same keyword arguments `main`'s core passed it), and the client's chunks go back as dicts.
The errors `classify_api_error` used to sort for core are raised as `ProviderError` with the same verdicts.
"""

from __future__ import annotations

import threading

from hermes_plugin.provider import ProviderError

from . import _hermes, directsdk

_POLL = 0.2
# The server's 400 when it bills a request to extra usage the account cannot draw.
THIRD_PARTY_EXTRA_USAGE = "third-party apps now draw from"


def stream(call):
    token = _hermes.bind(call)
    client = directsdk.Client(api_key=call.credential.secret if call.credential else None, timeout=call.timeout)
    stop = threading.Event()
    watcher = threading.Thread(target=_watch, args=(call, client, stop), daemon=True)
    watcher.start()
    try:
        for chunk in client.create(**request(call)):
            yield chunk.model_dump()
    except ProviderError:
        raise
    except Exception as error:
        raise translate(error) from error
    finally:
        stop.set()
        _hermes.unbind(token)


def _watch(call, client, stop):
    """The user's interrupt reaches the CLI at once, not at its next chunk."""
    while not stop.wait(_POLL):
        if call.cancelled():
            client.cancel()
            return


def request(call):
    """The keyword arguments `main`'s core passed `Client.create` for the same request."""
    kwargs = {"model": call.model, "messages": list(call.messages), "stream": True, "timeout": call.timeout}
    if call.tools:
        kwargs["tools"] = list(call.tools)
    if call.max_tokens is not None:
        kwargs["max_tokens"] = call.max_tokens
    if call.temperature is not None:
        kwargs["temperature"] = call.temperature
    if call.response_format is not None:
        kwargs["response_format"] = dict(call.response_format)
    if call.reasoning is not None:
        reasoning = {"enabled": call.reasoning.enabled}
        if call.reasoning.effort:
            reasoning["effort"] = call.reasoning.effort
        kwargs["extra_body"] = {"reasoning": reasoning}
    # A side task (title, summary) is one turn no later request replays: the client skips its cache write.
    if call.purpose == "auxiliary" or not call.session_id:
        kwargs["hermes_auxiliary"] = True
    return kwargs


def translate(error):
    """The verdict core's classifier gave each of the client's errors."""
    name = type(error).__name__
    # Hermes' stale-call watchdog and the slot cap stop a request through the client's cancel: a timeout.
    cancelled = str(error) == "Claude request cancelled" or name == "SlotCapacityCancelled"
    if isinstance(error, TimeoutError) or (isinstance(error, RuntimeError) and cancelled):
        return ProviderError(str(error), reason="timeout")
    if name == "ClaudeUpstreamConfigError":
        return ProviderError(str(error), reason="format_error", retryable=False, fallback=False)
    if name == "ClaudeExtraUsageBlocked":
        return ProviderError(str(error), reason="billing", retryable=False, fallback=False)
    if name == "ClaudeAPIError" and THIRD_PARTY_EXTRA_USAGE in str(error).lower():
        return ProviderError(
            'Claude refused this request and would bill it to extra usage ("Third-party apps now draw from your '
            'extra usage"), which this account cannot draw now. Claude Code runs as `hermes-agent` for this '
            "provider. Check the plan and extra-usage settings at https://claude.ai/settings/usage (on Team or "
            f"Enterprise, your workspace admin controls them). Upstream said: {str(error)[:400]}",
            reason="billing", retryable=False, fallback=False)
    if name == "ClaudeModelNotFound":
        return ProviderError(str(error), reason="model_not_found", retryable=False, fallback=True)
    if name == "RequestRejected":
        return ProviderError(str(error), reason="format_error", retryable=False, fallback=True)
    if name in ("ClaudeCodeLoggedOut", "ClaudeCodeMissing"):
        return ProviderError(str(error), reason="auth_permanent", status=401 if name == "ClaudeCodeLoggedOut" else None)
    status = getattr(error, "status_code", None)
    if name == "ClaudeAPIError" and isinstance(status, int):
        reason = {401: "auth", 403: "auth_permanent", 404: "model_not_found", 413: "payload_too_large",
                  429: "rate_limit", 529: "overloaded"}.get(status, "server_error" if status >= 500 else "unknown")
        resets = (getattr(error, "body", None) or {}).get("resets_at")
        return ProviderError(str(error), reason=reason, status=status,
                             retry_after=None if resets is None else _seconds_until(resets))
    return ProviderError(f"{name}: {error}" if str(error) else name, reason="unknown")


def _seconds_until(resets_at):
    import time

    try:
        return max(0.0, float(resets_at) - time.time())
    except (TypeError, ValueError):
        return None
