"""Masking for CDP/browser endpoint URLs before they are logged.

Some CDP gateways carry the access token in the URL path (``https://cdp.example.com/<token>``),
and urllib3 errors repeat it (``with url: /<token>/json/version``), so a resolved-endpoint log
line printed it whole (#158758). A 32+ char path segment is masked; the host after ``//`` never
is, and Chrome's own ``/devtools/<kind>/<id>`` (a UUID or 32 hex chars) is kept.
"""

import re

_CDP_PATH_TOKEN_RE = re.compile(
    r"(/devtools/[a-z_]+/(?:[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}|[0-9A-Fa-f]{32}))"
    r"(?![^/\s?#'\"<>])|(?<=/)(?<!://)[^/\s?#'\"<>]{32,}"
)


def mask_cdp_path_tokens(text: str) -> str:
    """Replace each token-length CDP URL path segment with ``***``."""
    return _CDP_PATH_TOKEN_RE.sub(lambda m: m.group(1) or "***", text)


def redact_cdp_url(value: object) -> str:
    """Mask secrets in a CDP/browser endpoint URL before it is logged.

    CDP discovery tokens are pure credentials, so unlike ``redact_sensitive_text``'s default (which
    passes web-URL query params and userinfo through for OAuth callbacks and magic links) this opts
    into URL credential redaction and masks long path segments."""
    from agent.redact import redact_sensitive_text

    text = redact_sensitive_text("" if value is None else str(value), redact_url_credentials=True)
    return mask_cdp_path_tokens(text) if text else text
