"""The Gemini API key provider (`gemini`) as a plugin model provider (plugin API 1.6): the entry points the
manifest names. main registered a `ProviderProfile` (its `api_key.py`) whose hooks Hermes' core called:
`build_extra_body` (the thinking config and the long-decode budget), `create_client` (the plugin's client on a
native Gemini base, the OpenAI client on `/openai` and proxies) and `validate_setup_api_key` (the free-tier
refusal). Here each is one function of `hermes_plugin.provider`'s protocol, and the code behind them is main's
(client, native_adapter, interactions, long_decode, gemini_family).

- `stream(call)`: one model request with the key Hermes picked (`[[provider]] keys`: GOOGLE_API_KEY before
  GEMINI_API_KEY, or a `hermes auth add gemini` row). On AI Studio's host, Gemini 3+ and the `-latest` aliases go
  to the Interactions API and the rest to `generateContent` (`providers.gemini.gemini_api` decides, as in main); a
  Vertex express base stays on `generateContent`; an OpenAI-compatible base (`.../openai`, a proxy) gets the chat
  completions request main's OpenAI client sent, with the thinking config nested under `extra_body.google`.
- `check_key(key, plugin)`: main's tier probe; a free-tier key is refused with main's words.
"""

import json
from collections.abc import Iterator, Mapping
from typing import Any

import httpx
from hermes_plugin import Plugin
from hermes_plugin.provider import KeyCheck, ProviderCall, ProviderError
from httpx_sse import EventSource

from .client import GeminiClient
from .from_core import bare_gemini_model_id, read_streaming_error_body
from .gemini_family import (
    DEFAULT_GEMINI_BASE_URL,
    build_gemini_thinking_config,
    gemini_top_thinking_level,
    is_gemini_openai_compat_base_url,
    is_native_gemini_base_url,
    snake_case_gemini_thinking_config,
)
from .long_decode import long_decode_max_output_tokens
from .native_adapter import USER_AGENT, GeminiAPIError, probe_gemini_tier
from .provider import _chunk, _failure, _with_signatures

PROVIDER = "gemini"
BASE_URL_VARIABLE = "GEMINI_BASE_URL"
MISSING_KEY = ("No usable credentials found for provider 'gemini'. Set GOOGLE_API_KEY, GEMINI_API_KEY.")
_FREE_TIER_NOTICE = (
    "", "❌ This Gemini API key is on the free tier (limited daily requests for Gemini Flash models).",
    "   Hermes typically makes 3-10 API calls per user turn (tool iterations + auxiliary tasks),",
    "   so the free tier is exhausted after a handful of messages and cannot sustain",
    "   an agent session.", "",
    "   To use a Gemini API key with Hermes, enable billing on your Google Cloud project and regenerate",
    "   the key in a billing-enabled project: https://aistudio.google.com/apikey", "",
    "   Alternatives with workable free usage: DeepSeek, OpenRouter (free models), Groq, Nous.", "",
    "Not saving Gemini as the default provider.")


def _base_url(plugin: Plugin) -> str:
    return (plugin.secret(BASE_URL_VARIABLE) or "").strip() or DEFAULT_GEMINI_BASE_URL


def _settings(plugin: Plugin) -> Mapping[str, Any]:
    """`providers.gemini` of config.yaml (main's `gemini_api` choice, per model too), read where main read it."""
    value = plugin.settings.get("providers")
    return value if isinstance(value, Mapping) else {}


def _extra_body(model: str, reasoning: Any, base_url: str) -> dict[str, Any]:
    """main's `GeminiProfile.build_extra_body`: native `thinking_config` (with the long-decode budget on a native
    base), or `extra_body.google.thinking_config` in snake case on AI Studio's OpenAI-compatible surface."""
    raw = build_gemini_thinking_config(model, reasoning)
    if not raw:
        return {}
    raw = gemini_top_thinking_level(model, reasoning, raw)
    if is_gemini_openai_compat_base_url(base_url):
        thinking = snake_case_gemini_thinking_config(raw)
        return {"extra_body": {"google": {"thinking_config": thinking}}} if thinking else {}
    budget = long_decode_max_output_tokens(model, reasoning)
    native = is_native_gemini_base_url(base_url)
    return {"thinking_config": raw, **({"max_output_tokens": budget} if budget and native else {})}


def stream(call: ProviderCall) -> Iterator[dict[str, Any]]:
    """One model request on a Gemini API key."""
    if call.credential is None or not call.credential.secret:
        raise ProviderError(MISSING_KEY, reason="auth", fallback=True)
    base_url = _base_url(call.plugin)
    model = bare_gemini_model_id(call.model) if is_native_gemini_base_url(base_url) else call.model
    reasoning = None if call.reasoning is None else {"enabled": call.reasoning.enabled,
                                                    "effort": call.reasoning.effort}
    extra = _extra_body(bare_gemini_model_id(call.model), reasoning, base_url)
    timeout = httpx.Timeout(connect=15.0, read=call.timeout, write=30.0, pool=30.0)
    if not is_native_gemini_base_url(base_url):
        yield from _openai_compatible(call, base_url, model, extra, timeout)
        return
    with httpx.Client(timeout=timeout, follow_redirects=False) as http:
        client = GeminiClient(api_key=call.credential.secret, base_url=base_url, http_client=http,
                              provider=_settings(call.plugin))
        try:
            for chunk in client.chat.completions.create(
                    model=model, messages=_with_signatures(call.messages), tools=list(call.tools) or None,
                    temperature=call.temperature, max_tokens=call.max_tokens,
                    response_format=call.response_format, stream=True, extra_body=extra, timeout=timeout):
                if call.cancelled():
                    return
                yield _chunk(chunk)
        except GeminiAPIError as error:
            raise _failure(error) from None


def _openai_compatible(call: ProviderCall, base_url: str, model: str, extra: Mapping[str, Any],
                       timeout: httpx.Timeout) -> Iterator[dict[str, Any]]:
    """An OpenAI-compatible base (AI Studio's `/openai`, a proxy): main handed it to the OpenAI client, so the
    request is a chat completion and the server's own chunks are the reply."""
    assert call.credential is not None
    body: dict[str, Any] = {"model": model, "messages": list(call.messages), "stream": True,
                            "stream_options": {"include_usage": True}, **dict(extra.get("extra_body") or {})}
    if call.tools:
        body["tools"] = list(call.tools)
    if call.max_tokens:
        body["max_tokens"] = call.max_tokens
    if call.temperature is not None:
        body["temperature"] = call.temperature
    if call.response_format:
        body["response_format"] = call.response_format
    headers = {"Authorization": f"Bearer {call.credential.secret}", "User-Agent": USER_AGENT}
    with httpx.Client(timeout=timeout, follow_redirects=False) as http, http.stream(
            "POST", base_url.rstrip("/") + "/chat/completions", json=body, headers=headers) as response:
        if response.status_code != 200:
            text = read_streaming_error_body(response)
            raise _failure(GeminiAPIError(f"HTTP {response.status_code}: {text[:500]}", status_code=response.status_code,
                                          response=response))
        for event in EventSource(response).iter_sse():
            if event.data == "[DONE]":
                return
            if call.cancelled():
                return
            try:
                chunk = json.loads(event.data)
            except json.JSONDecodeError:
                continue
            if isinstance(chunk, dict):
                yield chunk


def check_key(key: str, plugin: Plugin) -> KeyCheck:
    """main's `GeminiProfile.validate_setup_api_key`: refuse a free-tier key during setup; proceed when the probe
    cannot tell."""
    tier = probe_gemini_tier(key, _base_url(plugin))
    if tier == "free":
        return KeyCheck(ok=False, lines=("  Checking Gemini API tier...", *_FREE_TIER_NOTICE))
    verdict = "  Tier check: paid ✓" if tier == "paid" else "  Tier check: could not verify (proceeding anyway)."
    return KeyCheck(ok=True, lines=("  Checking Gemini API tier...", verdict, ""))
