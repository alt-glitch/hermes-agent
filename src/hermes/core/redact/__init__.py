"""Secret redaction: one engine for every text that leaves for a model, a store, a chat or a log.

Modules:
- ``engine``: ``Redactor``, ``Redacted``, ``RedactPolicy``, ``Mode``, ``Source``, ``StreamRedactor``,
  ``cap``; merges the spans every rule finds and masks each once, so redaction is idempotent.
- ``vocab``: vendor token grammars, secret-bearing key names and the value gates they share.
- ``views``: decoded and joined views (percent/JSON escapes, ANSI, control splits) mapped to raw offsets.
- ``shapes``: rules keyed on a credential's own shape (tokens, private keys, URLs, phones, exact values,
  one-time codes).
- ``fields``: rules keyed on the name a value is stored under (assignments, JSON/YAML/repr fields,
  flags, headers, connection strings, credential stores).
- ``cdp``: ``cdp_url``, a browser DevTools endpoint with its path token, query credentials and
  password masked.

Nothing here reads the environment, config or files: the caller resolves ``RedactPolicy`` once.
"""

from hermes.core.redact.cdp import cdp_url
from hermes.core.redact.engine import (
    REDACT_WALK_DEPTH_MARKER,
    REDACT_WALK_MAX_DEPTH,
    Mode,
    Redacted,
    Redactor,
    RedactPolicy,
    Source,
    StreamRedactor,
    cap,
)
from hermes.core.redact.shapes import ExactSecrets, OneTimeCode, OneTimeCodes
from hermes.core.redact.views import strip_shadow
from hermes.core.redact.vocab import (
    SECRET_HEADER_NAME_LIST,
    SECRET_HEADER_NAMES,
    SENSITIVE_QUERY_PARAMS,
    VENDOR_LITERALS,
    VENDOR_PATTERNS,
    canonical_url_param_name,
    is_secret_field_name,
    key_has_secret_keyword,
    mask_secret,
)

__all__ = [
    "REDACT_WALK_DEPTH_MARKER", "REDACT_WALK_MAX_DEPTH", "SECRET_HEADER_NAMES", "SECRET_HEADER_NAME_LIST",
    "SENSITIVE_QUERY_PARAMS", "VENDOR_LITERALS", "VENDOR_PATTERNS", "ExactSecrets", "Mode", "OneTimeCode",
    "OneTimeCodes", "RedactPolicy",
    "Redacted", "Redactor", "Source", "StreamRedactor", "canonical_url_param_name", "cap", "cdp_url",
    "is_secret_field_name",
    "key_has_secret_keyword", "mask_secret", "strip_shadow",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["cdp", "engine", "fields", "shapes", "views", "vocab"]
