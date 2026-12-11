"""Google OAuth 2.0 for the Chat bot and for the users who let it upload files as them, on google-auth.

The bot (`bot_credentials`, `Tokens`): a service account key (a file path or inline JSON) as
`service_account.Credentials.from_service_account_info`, else Application Default Credentials as
`google.auth.default()` finds them (gcloud's `application_default_credentials.json`, the metadata
server of a Google Cloud machine), as `main`'s `_load_sa_credentials_from`. ADC is resolved on first use,
in a thread (it may wait on the metadata server). google-auth owns the token: its signed assertion, its
exchange, and when it is stale.

The users (`UserTokens`): Chat's `media.upload` refuses service accounts, so `main` stored each user's
refresh token under the profile home after they ran `/setup-files`: `google_chat_user_tokens/<email>.json`,
and before that one shared `google_chat_user_token.json`. These are google-auth `authorized_user` files,
read with `google.oauth2.credentials.Credentials.from_authorized_user_info`; an expired one is refreshed
and written back owner-only, as `main`'s `oauth.py` did. google-auth refreshes them at Google's token
endpoint whatever the file says (a token file cannot send its refresh token elsewhere); the block's
`token_url` moves that endpoint to a stand-in.
"""

import asyncio
import json
import logging
import re
from pathlib import Path

import google.auth
import google.auth.credentials
import google.auth.exceptions
import google.auth.transport.requests
import google.oauth2.credentials
from google.oauth2 import service_account

from hermes.core.fs import Corrupt, read_json, write_secret
from hermes.core.secret import Secret

log = logging.getLogger("hermes.gateway.platforms.google_chat")

BOT_SCOPES = ("https://www.googleapis.com/auth/chat.bot", "https://www.googleapis.com/auth/pubsub")
_EMAIL_FILE = re.compile(r"[^a-z0-9._@-]+")

type Credentials = google.auth.credentials.Credentials


class Rejected(Exception):
    """Google's token endpoint refused the credential (revoked key, deleted account, bad signature)."""


class Unusable(Exception):
    """No credential can be built from the configuration; the message says what to fix."""


def bot_credentials(value: str | None) -> Credentials | None:
    """The bot's service account from a path or inline JSON (`main`'s messages); None: use ADC."""
    if not value:
        return None
    if value.lstrip().startswith("{"):
        try:
            info = json.loads(value)
        except ValueError as error:
            raise Unusable(f"Inline SA JSON is not valid JSON: {error}") from None
    else:
        found = read_json(value) if Path(value).is_file() else None
        if found is None:
            raise Unusable("Service Account JSON file not found at configured path.")
        if isinstance(found, Corrupt):
            raise Unusable(f"Service Account JSON file is not valid JSON: {found.reason}")
        info = found
    if not isinstance(info, dict):
        raise Unusable("Service Account JSON must be an object")
    try:
        return service_account.Credentials.from_service_account_info(info, scopes=BOT_SCOPES)
    except (ValueError, KeyError) as error:
        raise Unusable(f"Service Account JSON is not usable: {error}") from None


def _adc() -> Credentials:
    try:
        credentials, _project = google.auth.default(scopes=BOT_SCOPES)
    except google.auth.exceptions.DefaultCredentialsError as error:
        raise Unusable("No Service Account credentials configured and Application Default Credentials are "
                       "unavailable. Set GOOGLE_CHAT_SERVICE_ACCOUNT_JSON or run ``gcloud auth "
                       f"application-default login``. ADC error: {error}") from None
    return credentials


def _reason(error: google.auth.exceptions.RefreshError) -> str:
    """What the token endpoint said: its `error_description`, else google-auth's message."""
    answer = error.args[1] if len(error.args) > 1 and isinstance(error.args[1], dict) else {}
    return str(answer.get("error_description") or answer.get("error") or error)


class Tokens:
    """The bot's credentials and its access token, refreshed by google-auth when stale."""

    def __init__(self, credentials: Credentials | None,
                 request: google.auth.transport.requests.Request | None = None) -> None:
        self.credentials = credentials   # None: Application Default Credentials, found on first use
        self.request = request or google.auth.transport.requests.Request()
        self._lock: asyncio.Lock | None = None

    @property
    def email(self) -> str | None:
        found = getattr(self.credentials, "service_account_email", None)
        return found if isinstance(found, str) and "@" in found else None

    def forget(self) -> None:
        """Google refused the token: the next `get` fetches a new one."""
        if self.credentials is not None:
            self.credentials.token = None

    async def current(self) -> Credentials:
        """The credentials, Application Default Credentials found on first use (`Unusable`); the
        library that sends with them refreshes their token."""
        self._lock = self._lock or asyncio.Lock()
        async with self._lock:
            if self.credentials is None:
                self.credentials = await asyncio.to_thread(_adc)
            return self.credentials

    async def get(self) -> Secret:
        """The token; `Rejected` (Google refused the credential), `Unusable`, or `OSError` (no answer)."""
        credentials = await self.current()
        assert self._lock is not None
        async with self._lock:
            if not credentials.valid:
                try:
                    await asyncio.to_thread(credentials.refresh, self.request)
                except google.auth.exceptions.RefreshError as error:
                    if error.retryable:
                        raise OSError(f"token request failed: {_reason(error)}") from None
                    raise Rejected(_reason(error)) from None
                except google.auth.exceptions.TransportError as error:
                    raise OSError(f"token request failed: {error}") from None
            return Secret(str(credentials.token))


# --- the users' tokens ---------------------------------------------------------------------------


def token_file(home: Path, email: str | None) -> Path:
    """Where `main` kept *email*'s token (lowercased, unsafe characters as `_`), or the shared one."""
    if not email:
        return home / "google_chat_user_token.json"
    return home / "google_chat_user_tokens" / f"{_EMAIL_FILE.sub('_', email.strip().lower()) or '_unknown_'}.json"


class UserTokens:
    """Credentials of users who authorized uploads, read from their files and refreshed there."""

    def __init__(self, home: Path, request: google.auth.transport.requests.Request | None = None, *,
                 token_url: str | None = None) -> None:
        self.home, self.token_url = home, token_url
        self.request = request or google.auth.transport.requests.Request()
        self._cached: dict[str, google.oauth2.credentials.Credentials] = {}

    def forget(self, email: str | None) -> None:
        self._cached.pop(email or "", None)

    async def get(self, email: str | None) -> tuple[google.oauth2.credentials.Credentials, str | None] | None:
        """Usable credentials of *email*, else of the shared legacy file: (credentials, whose), or None."""
        for who in ([email] if email else []) + [None]:
            found = await self._one(who)
            if found is not None:
                return found, who
        return None

    async def _one(self, email: str | None) -> google.oauth2.credentials.Credentials | None:
        cached = self._cached.get(email or "")
        if cached is not None and cached.valid:
            return cached
        path = token_file(self.home, email)
        info = read_json(path) if path.is_file() else None
        if not isinstance(info, dict):
            if isinstance(info, Corrupt):
                log.warning("google_chat: the user token at %s is corrupt", path)
            return None
        try:   # no scopes: the user may have granted a subset, and scopes make refresh check them strictly
            credentials = google.oauth2.credentials.Credentials.from_authorized_user_info(info)
        except ValueError as error:
            log.warning("google_chat: the user token at %s is corrupt: %s", path, error)
            return None
        if self.token_url:   # the copy google-auth makes drops the expiry: carry it over
            moved = credentials.with_token_uri(self.token_url)
            moved.expiry, credentials = credentials.expiry, moved
        if not credentials.valid:
            if not (credentials.expired and credentials.refresh_token):
                return None
            try:
                await asyncio.to_thread(credentials.refresh, self.request)
            except google.auth.exceptions.GoogleAuthError as error:
                log.warning("google_chat: refreshing the user token at %s failed (the user should re-run "
                            "/setup-files): %s", path, error)
                return None
            stored = json.loads(credentials.to_json())
            stored["type"] = stored.get("type") or "authorized_user"
            try:
                await asyncio.to_thread(write_secret, path, json.dumps(stored, indent=2, ensure_ascii=False))
            except OSError as error:
                log.debug("google_chat: could not write the refreshed token to %s: %s", path, error)
        self._cached[email or ""] = credentials
        return credentials
