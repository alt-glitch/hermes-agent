"""The Gemini API key provider (`gemini`) as a plugin model provider (plugin API 1.6): the entry points the
manifest names. main registered a `ProviderProfile` (its `api_key.py`) whose hooks Hermes' core called:
`build_extra_body` (the thinking config and the long-decode budget), `create_client` (the plugin's client on a
native Gemini base, the OpenAI client on `/openai` and proxies) and `validate_setup_api_key` (the free-tier
refusal). Here each is one function of `hermes_plugin.provider`'s protocol, and the code behind them is main's
(client, native_adapter, interactions, long_decode, gemini_family).

- `stream(call)`: one model request with the key Hermes picked (`[[provider]] keys`: GOOGLE_API_KEY before
  GEMINI_API_KEY, or a `hermes auth add gemini` row). On AI Studio's host, Gemini 3+ and the `-latest` aliases go
  to the Interactions API and the rest to `generateContent` (`providers.gemini.gemini_api` decides, as in main); a
  Vertex express base stays on `generateContent`; side tasks always do (main's `auxiliary_chain`). An
  OpenAI-compatible GEMINI_BASE_URL (`.../openai`, a proxy), which main handed to its OpenAI client, is refused
  with a plain message naming the custom endpoint that serves it (PORTING.md).
- `check_key(key, plugin)`: main's tier probe; a free-tier key is refused with main's words.
"""

from collections.abc import Iterator, Mapping
from typing import Any

import httpx
from hermes_plugin import Plugin
from hermes_plugin.provider import KeyCheck, ProviderCall, ProviderError

from .client import GeminiClient
from .from_core import bare_gemini_model_id
from .gemini_family import (
    DEFAULT_GEMINI_BASE_URL,
    build_gemini_thinking_config,
    gemini_top_thinking_level,
    is_native_gemini_base_url,
)
from .long_decode import long_decode_max_output_tokens
from .native_adapter import GeminiAPIError, GeminiNativeClient, probe_gemini_tier
from .provider import _chunk, _failure, _with_signatures

PROVIDER = "gemini"
BASE_URL_VARIABLE = "GEMINI_BASE_URL"
MISSING_KEY = "No usable credentials found for provider 'gemini'. Set GOOGLE_API_KEY, GEMINI_API_KEY."
OPENAI_COMPATIBLE = ("GEMINI_BASE_URL ({url}) is not Gemini's native API (an OpenAI-compatible surface or a proxy): "
                     "this Hermes sends Gemini API key requests only to the native API. Add that address as a "
                     "custom endpoint (`hermes model`, Custom endpoint) or unset GEMINI_BASE_URL.")
_FREE_TIER_NOTICE = (
    "", "❌ This Gemini API key is on the free tier (limited daily requests for Gemini Flash models).",
    "   Hermes typically makes 3-10 API calls per user turn (tool iterations + auxiliary tasks),",
    "   so the free tier is exhausted after a handful of messages and cannot sustain",
    "   an agent session.", "",
    "   To use a Gemini API key with Hermes, enable billing on your Google Cloud project and regenerate",
    "   the key in a billing-enabled project: https://aistudio.google.com/apikey", "",
    "   Alternatives with workable free usage: DeepSeek, OpenRouter (free models), Groq, Nous.", "",
    "Not saving Gemini as the default provider.")


def _base_url(call: ProviderCall) -> str:
    """Where Hermes routes the request (`model.base_url`, else GEMINI_BASE_URL, else AI Studio: main's order)."""
    return call.base_url.strip() or DEFAULT_GEMINI_BASE_URL


def _settings(plugin: Plugin) -> Mapping[str, Any]:
    """main's `providers.gemini.gemini_api` (the `gemini_api` setting reads it there), in the shape main's client
    reads. main's per-model `providers.gemini.models.<model>.gemini_api` is not read (PORTING.md)."""
    return {"gemini_api": plugin.settings.get("gemini_api") or "auto"}


def _extra_body(model: str, reasoning: Any) -> dict[str, Any]:
    """main's `GeminiProfile.build_extra_body` on a native base: `thinking_config` and the long-decode budget."""
    raw = build_gemini_thinking_config(model, reasoning)
    if not raw:
        return {}
    raw = gemini_top_thinking_level(model, reasoning, raw)
    budget = long_decode_max_output_tokens(model, reasoning)
    return {"thinking_config": raw, **({"max_output_tokens": budget} if budget else {})}


def stream(call: ProviderCall) -> Iterator[dict[str, Any]]:
    """One model request on a Gemini API key."""
    if call.credential is None or not call.credential.secret:
        raise ProviderError(MISSING_KEY, reason="auth", fallback=True)
    base_url = _base_url(call)
    model = bare_gemini_model_id(call.model)
    reasoning = None if call.reasoning is None else {"enabled": call.reasoning.enabled,
                                                    "effort": call.reasoning.effort}
    extra = _extra_body(model, reasoning)
    timeout = httpx.Timeout(connect=15.0, read=call.timeout, write=30.0, pool=30.0)
    if not is_native_gemini_base_url(base_url):
        raise ProviderError(OPENAI_COMPATIBLE.format(url=base_url), reason="format_error", retryable=False)
    with httpx.Client(timeout=timeout, follow_redirects=False) as http:
        # main sent side tasks (`auxiliary_chain`) to generateContent, the conversation per model (`GeminiClient`).
        client = (GeminiNativeClient(api_key=call.credential.secret, base_url=base_url, http_client=http)
                  if call.purpose == "auxiliary" else
                  GeminiClient(api_key=call.credential.secret, base_url=base_url, http_client=http,
                               provider=_settings(call.plugin)))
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


def check_key(key: str, plugin: Plugin) -> KeyCheck:
    """main's `GeminiProfile.validate_setup_api_key`: refuse a free-tier key during setup; proceed when the probe
    cannot tell."""
    tier = probe_gemini_tier(key, (plugin.secret(BASE_URL_VARIABLE) or "").strip() or DEFAULT_GEMINI_BASE_URL)
    if tier == "free":
        return KeyCheck(ok=False, lines=("  Checking Gemini API tier...", *_FREE_TIER_NOTICE))
    verdict = "  Tier check: paid ✓" if tier == "paid" else "  Tier check: could not verify (proceeding anyway)."
    return KeyCheck(ok=True, lines=("  Checking Gemini API tier...", verdict, ""))
