"""Compatibility re-exports: model metadata lives in :mod:`providers.metadata`.

Exactly the names production code imports from here; new code imports ``providers.metadata``.
"""

from providers.metadata import (
    CHARS_PER_TOKEN, CODEX_CONTEXT_VARIANT_SUFFIX, DEFAULT_CONTEXT_LENGTHS, DEFAULT_FALLBACK_CONTEXT,
    MINIMUM_CONTEXT_LENGTH, codex_extended_window, detect_local_server_type, estimate_messages_tokens_rough,
    estimate_native_anthropic_messages_tokens_rough, estimate_native_anthropic_request_tokens_rough,
    estimate_request_tokens_rough, estimate_tokens_rough, fetch_codex_catalog_entries, fetch_endpoint_model_metadata,
    fetch_model_metadata, get_cached_context_length, get_context_length_from_provider_error, get_model_context_length,
    get_model_context_length_async, grok_supports_reasoning_effort, is_anthropic_fast_mode_model,
    is_codex_context_variant, is_grok_46_family, is_local_endpoint, is_output_cap_error,
    openai_model_rejects_reasoning, parse_available_output_tokens_from_error, parse_context_limit_from_error,
    query_ollama_num_ctx, query_ollama_supports_vision, save_provider_context_length,
    strip_codex_context_variant_suffix,
)
from providers.metadata.codex import (
    _bare_codex_slug, _codex_catalog_probe_allowed, _codex_oauth_token_fingerprint,
    _fetch_codex_oauth_context_lengths_with_source, _resolve_codex_oauth_context_length_with_source,
)
from providers.metadata.model_id import longest_key_match as _longest_key_match
from providers.metadata.store import cache_file as _cache_file
from providers.metadata.store import load_json_dict as _load_json_dict
from providers.metadata.store import load_openrouter_disk_cache as _load_model_metadata_disk_cache
from providers.metadata.table import URL_TO_PROVIDER as _URL_TO_PROVIDER
from providers.metadata.table import infer_provider_from_url as _infer_provider_from_url
from providers.metadata.table import strip_provider_prefix as _strip_provider_prefix
from providers.metadata.table import suggests_minimax_m3 as _model_name_suggests_minimax_m3
from providers.metadata.tokens import _count_image_tokens, _estimate_tools_tokens_rough

__all__ = [
    "CHARS_PER_TOKEN", "CODEX_CONTEXT_VARIANT_SUFFIX", "DEFAULT_CONTEXT_LENGTHS", "DEFAULT_FALLBACK_CONTEXT",
    "MINIMUM_CONTEXT_LENGTH", "_URL_TO_PROVIDER", "_bare_codex_slug", "_cache_file", "_codex_catalog_probe_allowed",
    "_codex_oauth_token_fingerprint", "_count_image_tokens", "_estimate_tools_tokens_rough",
    "_fetch_codex_oauth_context_lengths_with_source", "_infer_provider_from_url", "_load_json_dict",
    "_load_model_metadata_disk_cache", "_longest_key_match", "_model_name_suggests_minimax_m3",
    "_resolve_codex_oauth_context_length_with_source", "_strip_provider_prefix", "codex_extended_window",
    "detect_local_server_type", "estimate_messages_tokens_rough", "estimate_native_anthropic_messages_tokens_rough",
    "estimate_native_anthropic_request_tokens_rough", "estimate_request_tokens_rough", "estimate_tokens_rough",
    "fetch_codex_catalog_entries", "fetch_endpoint_model_metadata", "fetch_model_metadata", "get_cached_context_length",
    "get_context_length_from_provider_error", "get_model_context_length", "get_model_context_length_async",
    "grok_supports_reasoning_effort", "is_anthropic_fast_mode_model", "is_codex_context_variant", "is_grok_46_family",
    "is_local_endpoint", "is_output_cap_error", "openai_model_rejects_reasoning",
    "parse_available_output_tokens_from_error", "parse_context_limit_from_error", "query_ollama_num_ctx",
    "query_ollama_supports_vision", "save_provider_context_length", "strip_codex_context_variant_suffix",
]
