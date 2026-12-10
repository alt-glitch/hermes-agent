"""Model metadata: context windows, endpoint capability probes, and rough token estimates.

Modules:

* ``model_id``: ``ModelId`` (an id parsed once into vendor, name, version, date, variant and tokens) and
  ``ContextTable`` (a model -> window table matched on token boundaries, most specific key first).
* ``table``: the static family table ``DEFAULT_CONTEXT_LENGTHS``, family predicates, endpoint-scoped
  windows and the host -> provider rows.
* ``transport``: the offline switch, TLS policy, one bounded request, and the credential a probe sends.
* ``probe``: endpoint probes (``/models``, LM Studio, Ollama, llama.cpp, Anthropic, OpenRouter), each
  memoized per (kind, endpoint, model, credential) for the process, failures included.
* ``store``: ``context_length_cache.yaml`` and the TTL memo files in the profile home.
* ``resolve``: ``get_model_context_length``, the ordered table of window sources.
* ``codex``: Codex OAuth catalog windows and the ``-900k`` opt-in.
* ``overflow``: what a provider's rejection says about the window or the output budget.
* ``tokens``: rough token estimates for pre-flight checks and compression.

Importing this package does no I/O and imports no HTTP client, persistence layer or config reader.
"""

from providers.endpoint import is_local_url as is_local_endpoint
from providers.metadata.codex import (
    CODEX_CONTEXT_VARIANT_SUFFIX, codex_extended_window, fetch_codex_catalog_entries, is_codex_900k_base,
    is_codex_context_variant, strip_codex_context_variant_suffix,
)
from providers.metadata.model_id import ContextTable, ModelId, longest_key_match
from providers.metadata.overflow import (
    get_context_length_from_provider_error, is_output_cap_error, parse_available_output_tokens_from_error,
    parse_context_limit_from_error,
)
from providers.metadata.probe import Probe, ServerKind, fetch_endpoint_model_metadata, fetch_model_metadata, forget_probes
from providers.metadata.resolve import (
    detect_local_server_type, get_model_context_length, get_model_context_length_async, invalidate_cached_context_length,
    query_ollama_num_ctx, query_ollama_supports_vision, save_provider_context_length,
)
from providers.metadata.store import get_cached_context_length, save_context_length
from providers.metadata.table import (
    DEFAULT_CONTEXT_LENGTHS, DEFAULT_FALLBACK_CONTEXT, MINIMUM_CONTEXT_LENGTH, URL_TO_PROVIDER,
    grok_supports_reasoning_effort, infer_provider_from_url, is_anthropic_fast_mode_model, is_grok_46_family,
    openai_model_rejects_reasoning, strip_provider_prefix, table_lookup,
)
from providers.metadata.tokens import (
    CHARS_PER_TOKEN, estimate_messages_tokens_rough, estimate_native_anthropic_messages_tokens_rough,
    estimate_native_anthropic_request_tokens_rough, estimate_request_tokens_rough, estimate_tokens_rough,
    forget_message_token_memo,
)
from providers.metadata.transport import is_offline, offline, offline_config, resolve_verify

__all__ = [
    "CHARS_PER_TOKEN", "CODEX_CONTEXT_VARIANT_SUFFIX", "DEFAULT_CONTEXT_LENGTHS", "DEFAULT_FALLBACK_CONTEXT",
    "MINIMUM_CONTEXT_LENGTH", "URL_TO_PROVIDER", "ContextTable", "ModelId", "Probe", "ServerKind",
    "codex_extended_window", "detect_local_server_type", "estimate_messages_tokens_rough",
    "estimate_native_anthropic_messages_tokens_rough", "estimate_native_anthropic_request_tokens_rough",
    "estimate_request_tokens_rough", "estimate_tokens_rough", "fetch_codex_catalog_entries",
    "fetch_endpoint_model_metadata", "fetch_model_metadata", "forget_message_token_memo", "forget_probes",
    "get_cached_context_length", "get_context_length_from_provider_error", "get_model_context_length",
    "get_model_context_length_async", "grok_supports_reasoning_effort", "infer_provider_from_url",
    "invalidate_cached_context_length", "is_anthropic_fast_mode_model", "is_codex_900k_base",
    "is_codex_context_variant", "is_grok_46_family", "is_local_endpoint", "is_offline", "is_output_cap_error",
    "longest_key_match", "offline", "offline_config", "openai_model_rejects_reasoning",
    "parse_available_output_tokens_from_error", "parse_context_limit_from_error", "query_ollama_num_ctx",
    "query_ollama_supports_vision", "resolve_verify", "save_context_length", "save_provider_context_length",
    "strip_codex_context_variant_suffix", "strip_provider_prefix", "table_lookup",
]
