"""Structure-aware, fail-closed secret redaction of JSON-shaped payloads (trace uploads, dumps)."""

from __future__ import annotations

from typing import Any

from hermes_core.redact import Mode

__all__ = ["redact_structured"]

_FORCED = Mode(force=True)


def redact_structured(payload: Any) -> Any:
    """String leaves redacted with their key as context and numbers under credential keys masked,
    structure kept; a payload whose serialized form still redacts differently is withheld."""
    from agent.redact import _redact_enabled, _redactor

    return _redactor(_redact_enabled()).walk(payload, _FORCED)
