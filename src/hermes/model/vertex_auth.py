"""Google Vertex AI: OAuth2 access tokens and the OpenAI-compatible base URL (`main`'s `agent/vertex_adapter.py`),
through google-auth (the `vertex` extra, `main`'s).

Credentials: the service-account JSON at `VERTEX_CREDENTIALS_PATH`, else `GOOGLE_APPLICATION_CREDENTIALS` (each
only when the file exists), read from the profile's environment, never another profile's (main 7f64cce96d); with
neither, Application Default Credentials (`gcloud auth application-default login`), except when the process holds
a `GOOGLE_APPLICATION_CREDENTIALS` the profile does not (it came from another profile's `.env`). The project is
`VERTEX_PROJECT_ID`, else `vertex.project_id` in config.yaml, else the credentials' own; the region
`VERTEX_REGION`, else `vertex.region`, else `global` (the bare host: Gemini 3 previews are served only there).

Built credentials are kept per file *content* (path and SHA-256), one per file, so a rotated key file is picked up
even when its size and times did not change (main 56a2623316, 913b910434); a token is refreshed when it is missing,
expired or within five minutes of expiry. The settings are read again for every request, so a service-account
file set after an ADC failure serves the next one (main ef4cd77ffc). Routing reads the base URL without exchanging
a token (main 72aa6fdb46); each request asks for one.
"""

import dataclasses
import hashlib
import json
import logging
import os
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from hermes.core.endpoint import Endpoint

log = logging.getLogger("hermes.model.vertex")

HOST: Final = "aiplatform.googleapis.com"
DEFAULT_REGION: Final = "global"
SCOPES: Final = ("https://www.googleapis.com/auth/cloud-platform",)
REFRESH_MARGIN: Final = 300.0
NO_CREDENTIALS: Final = (
    "Vertex AI credentials could not be resolved. Vertex uses OAuth2 (not a static API key): provide a "
    "service-account JSON via GOOGLE_APPLICATION_CREDENTIALS (or VERTEX_CREDENTIALS_PATH) in ~/.hermes/.env, "
    "or run 'gcloud auth application-default login' for ADC. Set the GCP project/region under vertex: in "
    "config.yaml if they aren't embedded in the credentials. Run `hermes setup` to install Vertex support.")
NO_LIBRARY: Final = ("Vertex AI needs the vertex extra (google-auth is not installed): "
                     "pip install 'hermes-agent[vertex]'")
_ADC: Final = ("__adc__",)

type Key = tuple[str, ...]


class VertexUnavailable(Exception):
    """No usable credentials (`NO_CREDENTIALS`) or no google-auth (`NO_LIBRARY`); the text is the user's."""


@dataclasses.dataclass(frozen=True, slots=True)
class Settings:
    path: str | None      # the service-account file, when one is set and exists
    project: str | None   # the override; None: the credentials' own
    region: str
    borrowed_adc: bool    # the process's GOOGLE_APPLICATION_CREDENTIALS is not this profile's

    @classmethod
    def read(cls, environ: Mapping[str, str], config: Mapping[str, object] | None = None) -> Settings:
        section = (config or {}).get("vertex")
        block: Mapping[str, object] = section if isinstance(section, Mapping) else {}

        def setting(variable: str, key: str) -> str:
            return (environ.get(variable) or "").strip() or str(block.get(key) or "").strip()

        path = next((value for name in ("VERTEX_CREDENTIALS_PATH", "GOOGLE_APPLICATION_CREDENTIALS")
                     if (value := (environ.get(name) or "").strip()) and os.path.exists(value)), None)
        borrowed = bool(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")) and not environ.get(
            "GOOGLE_APPLICATION_CREDENTIALS")
        return cls(path, setting("VERTEX_PROJECT_ID", "project_id") or None,
                   setting("VERTEX_REGION", "region") or DEFAULT_REGION, borrowed)


def signs(endpoint: Endpoint) -> bool:
    """Whether a request to *endpoint* carries a Vertex token."""
    return endpoint.host == HOST or endpoint.host.endswith(f"-{HOST}")


def base_url(project: str, region: str = DEFAULT_REGION) -> str:
    host = HOST if region == "global" else f"{region}-{HOST}"
    return f"https://{host}/v1beta1/projects/{project}/locations/{region}/endpoints/openapi"


def endpoint_url(environ: Mapping[str, str], config: Mapping[str, object] | None = None) -> str:
    """The base URL for this profile's credentials, read without exchanging a token. Raises
    `VertexUnavailable`."""
    settings = Settings.read(environ, config)
    _creds, project = _cache.credentials(settings)
    project = settings.project or project
    if not project:
        raise VertexUnavailable(NO_CREDENTIALS)
    return base_url(project, settings.region)


def token(environ: Mapping[str, str], config: Mapping[str, object] | None = None) -> str:
    """A fresh access token for this profile's credentials. Raises `VertexUnavailable`."""
    return _cache.token(Settings.read(environ, config))


class _Cache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._built: dict[Key, tuple[Any, str | None]] = {}

    def credentials(self, settings: Settings) -> tuple[Any, str | None]:
        raw, key = _snapshot(settings.path)
        with self._lock:
            found = self._built.get(key)
        if found is not None:
            return found
        built = _build(settings, raw)
        with self._lock:   # one per file: a rotated file's old identity is never used again
            for old in [old for old in self._built if old != key and old[0] == key[0]]:
                del self._built[old]
            self._built[key] = built
        return built

    def token(self, settings: Settings) -> str:
        from google.auth.exceptions import GoogleAuthError
        from google.auth.transport.requests import Request

        try:
            creds, _project = self.credentials(settings)
            expiry = getattr(creds, "expiry", None)
            if (not creds.token or getattr(creds, "expired", False)
                    or (expiry is not None and _seconds_left(expiry) < REFRESH_MARGIN)):
                creds.refresh(Request())
            return str(creds.token)
        except (GoogleAuthError, OSError, ValueError) as error:
            log.error("Failed to resolve Vertex AI credentials: %s", error)
            with self._lock:
                self._built.pop(_snapshot(settings.path)[1], None)
            raise VertexUnavailable(NO_CREDENTIALS) from error


def _seconds_left(expiry: Any) -> float:
    import datetime

    if expiry.tzinfo is None:   # google-auth keeps naive UTC
        expiry = expiry.replace(tzinfo=datetime.UTC)
    return expiry.timestamp() - time.time()


def _snapshot(path: str | None) -> tuple[bytes | None, Key]:
    """The file's bytes and the key they make (path, SHA-256); ADC's fixed key without a file; the path alone
    when unreadable (google-auth then reads it itself)."""
    if path is None:
        return None, _ADC
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None, (path,)
    return raw, (path, hashlib.sha256(raw).hexdigest())


def _build(settings: Settings, raw: bytes | None) -> tuple[Any, str | None]:
    try:
        import google.auth
        from google.auth.exceptions import GoogleAuthError
        from google.oauth2 import service_account
    except ImportError as error:
        raise VertexUnavailable(NO_LIBRARY) from error
    try:
        if settings.path is not None:
            creds = (service_account.Credentials.from_service_account_info(json.loads(raw), scopes=SCOPES)
                     if raw is not None else
                     service_account.Credentials.from_service_account_file(settings.path, scopes=SCOPES))
            return creds, creds.project_id
        if settings.borrowed_adc:
            log.warning("Vertex ADC skipped for this profile: GOOGLE_APPLICATION_CREDENTIALS is set in the process "
                        "environment (from another profile's .env) but not in this profile's own config. Set "
                        "VERTEX_CREDENTIALS_PATH in this profile's .env instead of relying on ADC.")
            raise VertexUnavailable(NO_CREDENTIALS)
        creds, project = google.auth.default(scopes=SCOPES)
        return creds, project
    except (GoogleAuthError, OSError, ValueError, KeyError) as error:
        log.debug("Vertex AI credentials could not be loaded", exc_info=True)
        raise VertexUnavailable(NO_CREDENTIALS) from error


_cache = _Cache()
