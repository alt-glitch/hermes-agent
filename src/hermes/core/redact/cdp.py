"""A browser's DevTools (CDP) endpoint URL, masked before it reaches a log line, an error or the model.

Hosted CDP gateways carry the access token in the URL path (``wss://cdp.example.com/<token>``), and
urllib3 errors repeat it with the host cut off (``with url: /<token>/json/version``). Unlike a web
URL in prose, every credential such an endpoint carries is the browser itself, so all three places a
credential can sit are masked: a sensitive query parameter, the password of ``user:pass@``, and a
path segment of token length (32 characters or more). The host after ``//`` is never masked, and
Chrome's own ``/devtools/<kind>/<id>`` (a UUID or 32 hex characters) is kept: it names a target.
"""

import re

from hermes.core.redact.engine import Mode, Redactor
from hermes.core.redact.vocab import is_sensitive_url_param

_UUID_OR_HEX = r"(?:[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}|[0-9A-Fa-f]{32})"
_PATH_TOKEN = re.compile(rf"(/devtools/[a-z_]+/{_UUID_OR_HEX})(?![^/\s?#'\"<>])|(?<=/)(?<!://)[^/\s?#'\"<>]{{32,}}")
_QUERY = re.compile(r"([?&])([^=&#\s'\"<>]+)=([^&#\s'\"<>]*)")
_USERINFO = re.compile(r"((?:https?|wss?|ftp)://[^/\s:@]+):[^/\s@]+@", re.IGNORECASE)


def cdp_url(value: object, redactor: Redactor | None = None) -> str:
    """*value* (a URL, or an error text quoting one) with every credential of a CDP endpoint masked,
    after the ordinary redaction of *redactor*. The CDP rules hold even when the policy turns
    ordinary redaction off: they mask nothing but credentials."""
    text = (redactor or Redactor()).redact("" if value is None else str(value), Mode())
    text = _QUERY.sub(lambda m: f"{m[1]}{m[2]}=***" if is_sensitive_url_param(m[2]) else m[0], text)
    text = _PATH_TOKEN.sub(lambda m: m[1] or "***", text)
    return _USERINFO.sub(lambda m: f"{m[1]}:***@", text)
