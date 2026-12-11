"""The Google Chat REST API through google-api-python-client, as `main` drove it.

One discovery client (`build("chat", "v1")`'s document, the one bundled with the library) for every
call; each call runs in a worker thread over a fresh `google_auth_httplib2.AuthorizedHttp` carrying the
credentials it is made as (the bot's, or a user's for `media.upload`), because httplib2 connections are
not thread-safe (`main`: `_new_authed_http`). google-auth refreshes the token and retries a 401 once.

`run` returns Chat's answer whatever its status (`Answer`), or raises what cannot be one: `NotSent` (no
token, or the connection never opened: nothing happened) and `Lost` (sent, no answer: it may have
happened). The root URL is the block's `chat_url` (a stand-in), else Google's.
"""

import asyncio
import io
import json
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import google.auth.credentials
import google.auth.exceptions
import google.auth.transport.requests
import google_auth_httplib2
import googleapiclient.discovery
import googleapiclient.discovery_cache
import googleapiclient.errors
import googleapiclient.http
import httplib2
import requests

from hermes.gateway.platforms.http_client import Lost, NotSent
from hermes.gateway.types import Wait

CHAT = "https://chat.googleapis.com"
TIMEOUT = 30.0   # `main`'s httplib2.Http(timeout=30)
UPLOAD_TIMEOUT = 120.0

type ChatRequest = googleapiclient.http.HttpRequest
type Make = Callable[[Any], ChatRequest]   # the discovery client (dynamic, untyped) -> one request


@dataclass(frozen=True, slots=True)
class Answer:
    """Chat's answer: its status, its JSON object (empty when none), its `Retry-After` wait."""

    status: int
    body: dict[str, Any] = field(default_factory=dict)
    retry_after: Wait | None = None
    text: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class Chat:
    def __init__(self, root: str = CHAT) -> None:
        # The bundled document with its root moved: `client_options.api_endpoint` would move the API but
        # keep uploads on https, which a plain-HTTP stand-in cannot answer.
        document = json.loads(googleapiclient.discovery_cache.get_static_doc("chat", "v1") or "{}")
        document["rootUrl"] = root.rstrip("/") + "/"
        self.service = googleapiclient.discovery.build_from_document(document, http=httplib2.Http(timeout=TIMEOUT))

    async def run(self, make: Make, credentials: google.auth.credentials.Credentials, *,
                  timeout: float = TIMEOUT) -> Answer:
        return await asyncio.to_thread(self._run, make, credentials, timeout)

    def _run(self, make: Make, credentials: google.auth.credentials.Credentials, timeout: float) -> Answer:
        http = google_auth_httplib2.AuthorizedHttp(credentials, http=httplib2.Http(timeout=timeout))
        try:
            request = make(self.service)
        except TypeError as error:   # the discovery client checks each parameter against Chat's pattern
            raise NotSent(f"not a Chat request: {error}") from None
        try:
            found = request.execute(http=http)
        except googleapiclient.errors.HttpError as error:
            return _answer(error)
        except google.auth.exceptions.GoogleAuthError as error:   # the token could not be had: nothing was sent
            raise NotSent(f"no Google token: {error}") from None
        except (ConnectionRefusedError, httplib2.ServerNotFoundError, ssl.SSLCertVerificationError) as error:
            raise NotSent(str(error) or type(error).__name__) from None
        except (OSError, httplib2.HttpLib2Error) as error:
            raise Lost(str(error) or type(error).__name__) from None
        return Answer(200, found if isinstance(found, dict) else {})

    async def download(self, make: Make, credentials: google.auth.credentials.Credentials, limit: int) -> bytes:
        """A media download (`media.download_media`), refusing more than *limit* bytes (`ValueError`)."""
        return await asyncio.to_thread(self._download, make, credentials, limit)

    def _download(self, make: Make, credentials: google.auth.credentials.Credentials, limit: int) -> bytes:
        try:
            request = make(self.service)
        except TypeError as error:
            raise NotSent(f"not a Chat request: {error}") from None
        request.http = google_auth_httplib2.AuthorizedHttp(credentials, http=httplib2.Http(timeout=60.0))
        buffer = _Capped(limit)
        downloader, done = googleapiclient.http.MediaIoBaseDownload(buffer, request), False
        try:
            while not done:
                _progress, done = downloader.next_chunk()
        except googleapiclient.errors.HttpError as error:
            raise Lost(f"download failed: HTTP {error.status_code}") from None
        except google.auth.exceptions.GoogleAuthError as error:
            raise NotSent(f"no Google token: {error}") from None
        except (ConnectionRefusedError, httplib2.ServerNotFoundError, ssl.SSLCertVerificationError) as error:
            raise NotSent(str(error) or type(error).__name__) from None
        except (OSError, httplib2.HttpLib2Error) as error:
            raise Lost(str(error) or type(error).__name__) from None
        return buffer.getvalue()


class _Capped(io.BytesIO):
    """A download buffer that refuses to grow past *limit* bytes."""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self.limit = limit

    def write(self, data: Any) -> int:
        if self.tell() + len(data) > self.limit:
            raise ValueError(f"the file is larger than {self.limit} bytes")
        return super().write(data)


def _answer(error: googleapiclient.errors.HttpError) -> Answer:
    raw = error.content.decode("utf-8", "replace") if isinstance(error.content, bytes) else str(error.content)
    try:
        parsed = json.loads(raw or "null")
    except ValueError:
        parsed = None
    retry = error.resp.get("retry-after") if hasattr(error.resp, "get") else None
    return Answer(int(error.status_code or 0), parsed if isinstance(parsed, dict) else {}, Wait.parse(retry), raw)


async def download_uri(uri: str, credentials: google.auth.credentials.Credentials, limit: int) -> bytes:
    """An attachment's `downloadUri` with the bot's token (`main`: `AuthorizedSession(...).get`), refusing
    more than *limit* bytes (`ValueError`). requests drops the token on a redirect to another host."""
    return await asyncio.to_thread(_download_uri, uri, credentials, limit)


def _download_uri(uri: str, credentials: google.auth.credentials.Credentials, limit: int) -> bytes:
    session = google.auth.transport.requests.AuthorizedSession(credentials)
    try:
        with session.get(uri, timeout=60.0, stream=True) as response:
            if response.status_code != 200:
                raise Lost(f"download failed: HTTP {response.status_code}")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data += chunk
                if len(data) > limit:
                    raise ValueError(f"the file is larger than {limit} bytes")
            return bytes(data)
    except google.auth.exceptions.GoogleAuthError as error:
        raise NotSent(f"no Google token: {error}") from None
    except requests.ConnectionError as error:
        raise NotSent(str(error)) from None
    except requests.RequestException as error:
        raise Lost(str(error)) from None
    finally:
        session.close()
