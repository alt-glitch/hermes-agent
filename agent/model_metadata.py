"""Facade for other subsystems: model metadata lives in :mod:`providers.metadata`.

Exactly the names code outside the model stack imports from here; the model stack imports
``providers.metadata`` directly.
"""

from providers.metadata import (
    CHARS_PER_TOKEN, DEFAULT_CONTEXT_LENGTHS, DEFAULT_FALLBACK_CONTEXT, MINIMUM_CONTEXT_LENGTH,
    estimate_messages_tokens_rough, estimate_native_anthropic_messages_tokens_rough,
    estimate_native_anthropic_request_tokens_rough, estimate_request_tokens_rough, estimate_tokens_rough,
    fetch_model_metadata, get_cached_context_length, get_context_length_from_provider_error, get_model_context_length,
    get_model_context_length_async, is_local_endpoint, is_output_cap_error, parse_available_output_tokens_from_error,
    query_ollama_num_ctx, save_provider_context_length,
)
from providers.metadata.model_id import longest_key_match as _longest_key_match
from providers.metadata.store import load_openrouter_disk_cache as _load_model_metadata_disk_cache
from providers.metadata.table import infer_provider_from_url as _infer_provider_from_url
from providers.metadata.table import strip_provider_prefix as _strip_provider_prefix
from providers.metadata.table import suggests_minimax_m3 as _model_name_suggests_minimax_m3
from providers.metadata.tokens import _estimate_tools_tokens_rough

__all__ = [
    "CHARS_PER_TOKEN", "DEFAULT_CONTEXT_LENGTHS", "DEFAULT_FALLBACK_CONTEXT", "MINIMUM_CONTEXT_LENGTH",
    "_estimate_tools_tokens_rough", "_infer_provider_from_url", "_load_model_metadata_disk_cache", "_longest_key_match",
    "_model_name_suggests_minimax_m3", "_strip_provider_prefix", "estimate_messages_tokens_rough",
    "estimate_native_anthropic_messages_tokens_rough", "estimate_native_anthropic_request_tokens_rough",
    "estimate_request_tokens_rough", "estimate_tokens_rough", "fetch_model_metadata", "get_cached_context_length",
    "get_context_length_from_provider_error", "get_model_context_length", "get_model_context_length_async",
    "is_local_endpoint", "is_output_cap_error", "parse_available_output_tokens_from_error", "query_ollama_num_ctx",
    "save_provider_context_length",
]
