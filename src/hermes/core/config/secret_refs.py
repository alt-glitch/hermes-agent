"""Stable credential variable names shared by named providers, CLI setup and Desktop.

The readable part of a variable is deliberately lossy. Its suffix distinguishes names that
slug alike and endpoints with the same host but different schemes or URL paths.
"""

import hashlib
import re
from urllib.parse import urlparse


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8].upper()


def _slug(text: str) -> str:
    return re.sub("[^A-Z0-9]+", "_", text.upper()).strip("_")


def provider_key_env(name: str) -> str:
    return f"HERMES_PROVIDER_{_slug(name) or 'CUSTOM'}_{_digest(name)}_API_KEY"


def endpoint_key_env(base_url: str) -> str:
    parsed = urlparse(base_url.strip())
    if not parsed.hostname:
        return "HERMES_MODEL_API_KEY"
    identity = parsed.hostname + (f"_{parsed.port}" if parsed.port else "")
    path = parsed.path.strip("/")
    if path and path.lower() != "v1":
        identity = f"{identity}_{path}"
    port = parsed.port or {"http": 80, "https": 443}.get(parsed.scheme.lower(), "")
    canonical = f"{parsed.scheme.lower()}://{parsed.hostname.lower()}:{port}{parsed.path.rstrip('/')}"
    return f"HERMES_CUSTOM_{_slug(identity + '_' + _digest(canonical))}_API_KEY"
