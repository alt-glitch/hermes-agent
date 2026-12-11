"""Reaching the network from a tool: the one address classifier, the SSRF guard, the user's website
blocklist, and a standard-library HTTP client that enforces both on every hop and connection.

- `address`: `AddressClass` and `classify(ip)` (TS18: one predicate for every URL consumer).
- `ssrf`: `UrlPolicy` (parsed per call from config and environment), `Refusal`, `Blocked`,
  `normalize_url`, `hostname`.
- `url_secrets`: `url_carries_secret` (a URL that would hand a credential to whoever serves it),
  `held_secrets` and `exact_redactor` (the profile's own secret values, masked before any cut).
- `blocklist`: `WebsitePolicy` and its `Block`, with `main`'s refusal wording.
- `http_client`: `Http` (request, download), `Response`, `HttpError`, `TooLarge`, `multipart`, `Part`,
  `Endpoints` / `DIRECT` (where a vendor's fixed origin goes; a stand-in moves it).
"""

from hermes.tools.net.address import AddressClass, classify, parse_ip
from hermes.tools.net.blocklist import Block, WebsitePolicy
from hermes.tools.net.http_client import (
    DIRECT,
    USER_AGENT,
    Endpoints,
    Http,
    HttpError,
    Part,
    Response,
    TooLarge,
    multipart,
)
from hermes.tools.net.ssrf import HTTP_SCHEMES, Blocked, Refusal, UrlPolicy, hostname, normalize_url
from hermes.tools.net.url_secrets import exact_redactor, held_secrets, url_carries_secret

__all__ = [
    "DIRECT",
    "HTTP_SCHEMES",
    "USER_AGENT",
    "AddressClass",
    "Block",
    "Blocked",
    "Endpoints",
    "Http",
    "HttpError",
    "Part",
    "Refusal",
    "Response",
    "TooLarge",
    "UrlPolicy",
    "WebsitePolicy",
    "classify",
    "exact_redactor",
    "held_secrets",
    "hostname",
    "multipart",
    "normalize_url",
    "parse_ip",
    "url_carries_secret",
]
