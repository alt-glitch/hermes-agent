"""Header names whose value is a credential, for callers that build their own header handling
(MCP config, debug-share redaction). Masking itself is ``hermes_core.redact``'s."""

from hermes_core.redact import SECRET_HEADER_NAME_LIST, SECRET_HEADER_NAMES

_SECRET_HEADER_NAMES = SECRET_HEADER_NAMES

__all__ = ["SECRET_HEADER_NAME_LIST"]
