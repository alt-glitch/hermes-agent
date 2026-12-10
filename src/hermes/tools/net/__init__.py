"""Reaching the network from a tool: the one address classifier, the SSRF guard, the user's website
blocklist, and a standard-library HTTP client that enforces both on every hop and connection.

- `_address`: `AddressClass` and `classify(ip)` (TS18: one predicate for every URL consumer).
- `_policy`: `UrlPolicy` (parsed per call from config and environment), `Refusal`, `Blocked`,
  `normalize_url`, `hostname`.
- `_secrets`: `url_carries_secret` (a URL that would hand a credential to whoever serves it),
  `held_secrets` and `exact_redactor` (the profile's own secret values, masked before any cut).
- `_website`: `WebsitePolicy` and its `Block`, with `main`'s refusal wording.
- `_http`: `Http` (request, download), `Response`, `HttpError`, `TooLarge`, `multipart`, `Part`,
  `Endpoints` / `DIRECT` (where a vendor's fixed origin goes; a stand-in moves it).
"""

from hermes.tools.net._address import AddressClass, classify, parse_ip
from hermes.tools.net._http import DIRECT, USER_AGENT, Endpoints, Http, HttpError, Part, Response, TooLarge, multipart
from hermes.tools.net._policy import HTTP_SCHEMES, Blocked, Refusal, UrlPolicy, hostname, normalize_url
from hermes.tools.net._secrets import exact_redactor, held_secrets, url_carries_secret
from hermes.tools.net._website import Block, WebsitePolicy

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
