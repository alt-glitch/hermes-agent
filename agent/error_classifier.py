"""The names callers import from here; the classifier is ``providers.errors``."""

from providers.errors import (
    CODEX_ACCOUNT_MODEL_ENTITLEMENT_MARKER,
    CONTEXT_PRESSURE_REASON_VALUES,
    CONTEXT_PRESSURE_REASONS,
    MODEL_NOT_FOUND_PATTERNS as _MODEL_NOT_FOUND_PATTERNS,
    PROVIDER_STREAM_EMPTY_FRAME_ERROR_CODE,
    PROVIDER_STREAM_NON_JSON_ERROR_CODE,
    RETRYABLE_CLIENT_REASONS,
    TRANSIENT_REASONS,
    UNSUPPORTED_PARAM_MARKERS,
    Classified as ClassifiedError,
    Reason as FailoverReason,
    classify as classify_api_error,
    extract_status_code as _extract_status_code,
    is_reasoning_field_rejection,
    is_reasoning_required_rejection,
    names_quota_exhaustion,
)

__all__ = [
    "CODEX_ACCOUNT_MODEL_ENTITLEMENT_MARKER",
    "CONTEXT_PRESSURE_REASONS",
    "CONTEXT_PRESSURE_REASON_VALUES",
    "PROVIDER_STREAM_EMPTY_FRAME_ERROR_CODE",
    "PROVIDER_STREAM_NON_JSON_ERROR_CODE",
    "RETRYABLE_CLIENT_REASONS",
    "TRANSIENT_REASONS",
    "UNSUPPORTED_PARAM_MARKERS",
    "_MODEL_NOT_FOUND_PATTERNS",
    "ClassifiedError",
    "FailoverReason",
    "_extract_status_code",
    "classify_api_error",
    "is_reasoning_field_rejection",
    "is_reasoning_required_rejection",
    "names_quota_exhaustion",
]
