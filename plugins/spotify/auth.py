"""Spotify OAuth (loopback PKCE): settings, the token file, login, refresh, status and logout.

Under the previous plugin API the tokens lived in Hermes' own `auth.json` (`providers.spotify`), written
through Hermes' private auth-store functions. A plugin may not write that file, so the tokens now live in
`<plugin data folder>/tokens.json` (mode 0600), owned and refreshed by this module; existing users sign in
once more. Every read-modify-write of the file holds `tokens.lock` (a file lock, so two Hermes processes of
one profile do not refresh over each other) and every write replaces the file whole.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from collections.abc import Generator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from hermes_plugin import CliContext, Plugin

DEFAULT_REDIRECT_URI = "http://127.0.0.1:43827/spotify/callback"
DOCS_URL = "https://hermes-agent.nousresearch.com/docs/user-guide/features/spotify"
DASHBOARD_URL = "https://developer.spotify.com/dashboard"
ACCESS_TOKEN_REFRESH_SKEW_SECONDS = 120
DEFAULT_SCOPE = " ".join((
    "user-modify-playback-state", "user-read-playback-state", "user-read-currently-playing",
    "user-read-recently-played", "playlist-read-private", "playlist-read-collaborative",
    "playlist-modify-public", "playlist-modify-private", "user-library-read", "user-library-modify",
    # Playlist cover uploads need it on top of the playlist-modify scopes.
    "ugc-image-upload",
))
TOKENS = "tokens.json"
_TOKEN_KEYS = ("access_token", "refresh_token", "expires_at", "expires_in", "obtained_at")


class AuthError(Exception):
    """A login problem worded for a person. `relogin` says only a new `hermes spotify login` fixes it."""

    def __init__(self, message: str, code: str = "", *, relogin: bool = False) -> None:
        super().__init__(message)
        self.code, self.relogin = code, relogin


# -- the plugin in this profile -------------------------------------------------------------------------

_active: Plugin | None = None


def setup(plugin: Plugin) -> None:
    """`[plugin] setup`: keep the handle for `available`, the one hook Hermes calls without one."""
    global _active
    _active = plugin


def available() -> bool:
    """The tools' `available` check: offered to the model only while a login is stored."""
    try:
        return _active is not None and bool(auth_status(_active).get("logged_in"))
    except Exception:
        return False


# -- settings ----------------------------------------------------------------------------------------------

def _clean(value: Any) -> str:
    return str(value or "").strip()


def _first(*candidates: Any) -> str:
    return next((c for c in map(_clean, candidates) if c), "")


def client_id(plugin: Plugin, explicit: str | None = None, state: dict[str, Any] | None = None) -> str:
    found = _first(explicit, plugin.settings.get("client_id"), (state or {}).get("client_id"))
    if found:
        return found
    raise AuthError("Spotify client_id is required. Set HERMES_SPOTIFY_CLIENT_ID or pass --client-id.",
                    "spotify_client_id_missing")


def redirect_uri(plugin: Plugin, explicit: str | None = None, state: dict[str, Any] | None = None) -> str:
    return _first(explicit, plugin.settings.get("redirect_uri"), (state or {}).get("redirect_uri"),
                  DEFAULT_REDIRECT_URI)


def api_base_url(plugin: Plugin) -> str:
    return _first(plugin.settings.get("api_base_url"), "https://api.spotify.com/v1").rstrip("/")


def accounts_base_url(plugin: Plugin) -> str:
    return _first(plugin.settings.get("accounts_base_url"), "https://accounts.spotify.com").rstrip("/")


def _scope_string(raw_scope: str | None = None) -> str:
    """Requested scope, whitespace-normalized and de-duplicated (order kept)."""
    return " ".join(dict.fromkeys((raw_scope or DEFAULT_SCOPE).split()))


# -- the token file ----------------------------------------------------------------------------------------

_thread_lock = threading.RLock()


@contextmanager
def _locked(plugin: Plugin) -> Generator[None]:
    """Hold the profile's token lock: one thread of this process, and one process, at a time."""
    with _thread_lock, open(plugin.data_dir / "tokens.lock", "a+b") as handle:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def tokens_path(plugin: Plugin) -> Path:
    return plugin.data_dir / TOKENS


def load_state(plugin: Plugin) -> dict[str, Any]:
    """The stored login, or {} when there is none (an unreadable file counts as none, and is logged)."""
    path = tokens_path(plugin)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        plugin.log.warning("spotify: ignoring unreadable %s: %s", path, error)
        return {}
    return state if isinstance(state, dict) else {}


def save_state(plugin: Plugin, state: dict[str, Any]) -> Path:
    """Write *state* owner-only (0600) and whole: a reader never sees half a file or a wider mode."""
    path = tokens_path(plugin)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.part")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


def _is_expiring(expires_at: Any, skew_seconds: float) -> bool:
    try:
        expires = datetime.fromisoformat(str(expires_at)).timestamp()
    except (TypeError, ValueError):
        return True
    return expires <= time.time() + skew_seconds


# -- the token endpoint ------------------------------------------------------------------------------------

def _token_post(accounts: str, data: dict[str, str], *, timeout_seconds: float, what: str, failed_code: str,
                invalid_code: str, invalid_message: str, failed_suffix: str = "",
                relogin_required: bool = False) -> dict[str, Any]:
    """POST to Spotify's `/api/token` and return the JSON payload, or raise a shaped AuthError."""
    request = Request(f"{accounts}/api/token", data=urlencode(data).encode(), method="POST",
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            body = response.read()
    except HTTPError as error:
        detail = error.read().decode("utf-8", "replace").strip()
        raise AuthError(f"Spotify {what} failed.{failed_suffix}" + (f" Response: {detail}" if detail else ""),
                        failed_code, relogin=relogin_required) from None
    except (URLError, OSError) as error:
        raise AuthError(f"Spotify {what} failed: {error}", failed_code) from None
    try:
        payload = json.loads(body)
    except ValueError:
        # A captive portal or proxy page, not Spotify rejecting the grant: no relogin, so the
        # refresh token is not dropped over a transient network problem.
        raise AuthError(f"Spotify {what} returned a non-JSON response (a proxy or captive portal?).",
                        failed_code) from None
    if not isinstance(payload, dict) or not _clean(payload.get("access_token")):
        raise AuthError(invalid_message, invalid_code, relogin=relogin_required)
    return payload


def _token_payload_to_state(payload: dict[str, Any], *, client: str, redirect: str, requested_scope: str,
                            api_base: str, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        expires_in = max(0, int(payload.get("expires_in", 0)))
    except (TypeError, ValueError):
        expires_in = 0
    now = datetime.now(UTC)
    state = dict(previous or {})
    state.pop("last_auth_error", None)
    state.update({
        "client_id": client, "redirect_uri": redirect, "api_base_url": api_base,
        "scope": requested_scope,
        "granted_scope": str(payload.get("scope") or requested_scope).strip(),
        "token_type": _clean(payload.get("token_type", "Bearer") or "Bearer") or "Bearer",
        "access_token": _clean(payload.get("access_token")),
        "refresh_token": _clean(payload.get("refresh_token") or state.get("refresh_token")),
        "obtained_at": now.isoformat(),
        "expires_at": datetime.fromtimestamp(now.timestamp() + expires_in, tz=UTC).isoformat(),
        "expires_in": expires_in, "auth_type": "oauth_pkce",
    })
    return state


def refresh_oauth_state(plugin: Plugin, state: dict[str, Any], *, timeout_seconds: float = 20.0) -> dict[str, Any]:
    refresh_token = _clean(state.get("refresh_token"))
    if not refresh_token:
        raise AuthError("Spotify refresh token missing. Run `hermes spotify login` again.",
                        "spotify_refresh_token_missing", relogin=True)
    client = client_id(plugin, state=state)
    payload = _token_post(
        accounts_base_url(plugin), {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client},
        timeout_seconds=timeout_seconds, what="token refresh", failed_code="spotify_refresh_failed",
        invalid_code="spotify_refresh_invalid",
        invalid_message="Spotify refresh response did not include an access_token.",
        failed_suffix=" Run `hermes spotify login` again.", relogin_required=True)
    return _token_payload_to_state(payload, client=client, redirect=redirect_uri(plugin, state=state),
                                   requested_scope=str(state.get("scope") or DEFAULT_SCOPE),
                                   api_base=api_base_url(plugin), previous=state)


def resolve_runtime_credentials(plugin: Plugin, *, force_refresh: bool = False, refresh_if_expiring: bool = True,
                                refresh_skew_seconds: float = ACCESS_TOKEN_REFRESH_SKEW_SECONDS) -> dict[str, Any]:
    """The access token to call the Web API with, refreshed first when it expires within the skew (or
    when *force_refresh*). A refresh Spotify refuses drops the dead tokens, so later calls fail fast."""
    with _locked(plugin):
        state = load_state(plugin)
        if not state:
            raise AuthError("Spotify is not authenticated. Run `hermes spotify login` first.",
                            "spotify_auth_missing", relogin=True)
        should_refresh = force_refresh or (refresh_if_expiring
                                           and _is_expiring(state.get("expires_at"), refresh_skew_seconds))
        if should_refresh:
            try:
                state = refresh_oauth_state(plugin, state)
                save_state(plugin, state)
            except AuthError as error:
                if error.relogin and state.get("refresh_token"):
                    for key in _TOKEN_KEYS:
                        state.pop(key, None)
                    state["last_auth_error"] = {"message": str(error), "code": error.code or "refresh_failed",
                                                "reason": "runtime_refresh_failure", "relogin_required": True,
                                                "at": datetime.now(UTC).isoformat()}
                    try:
                        save_state(plugin, state)
                    except OSError as save_error:
                        plugin.log.debug("spotify: could not store the dropped login: %s", save_error)
                raise
    access_token = _clean(state.get("access_token"))
    if not access_token:
        raise AuthError("Spotify access token missing. Run `hermes spotify login` again.",
                        "spotify_access_token_missing", relogin=True)
    return {"access_token": access_token, "token_type": str(state.get("token_type") or "Bearer"),
            "base_url": api_base_url(plugin), "scope": _clean(state.get("granted_scope") or state.get("scope")),
            "expires_at": state.get("expires_at")}


def auth_status(plugin: Plugin) -> dict[str, Any]:
    state = load_state(plugin)
    if not state:
        return {"logged_in": False}
    expires_at = state.get("expires_at")
    refresh_token = _clean(state.get("refresh_token"))
    return {
        "logged_in": bool(refresh_token or not _is_expiring(expires_at, 0)),
        "auth_type": state.get("auth_type", "oauth_pkce"), "client_id": state.get("client_id"),
        "redirect_uri": state.get("redirect_uri"),
        "scope": state.get("granted_scope") or state.get("scope"), "expires_at": expires_at,
        "api_base_url": state.get("api_base_url"), "has_refresh_token": bool(refresh_token),
    }


def logout(plugin: Plugin) -> bool:
    """Drop the stored Spotify login. True when something was removed."""
    with _locked(plugin):
        try:
            tokens_path(plugin).unlink()
        except FileNotFoundError:
            return False
    return True


# -- login ---------------------------------------------------------------------------------------------------

def _pkce_code_verifier(length: int = 64) -> str:
    return base64.urlsafe_b64encode(os.urandom(length)).decode("ascii").rstrip("=")[:128]


def _pkce_code_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _authorize_url(*, client: str, redirect: str, scope: str, state: str, code_challenge: str, accounts: str) -> str:
    query = urlencode({"client_id": client, "response_type": "code", "redirect_uri": redirect, "scope": scope,
                       "state": state, "code_challenge_method": "S256", "code_challenge": code_challenge})
    return f"{accounts}/authorize?{query}"


def _save_setting(ctx: CliContext, key: str, value: str) -> bool:
    """Store a setting the way a user would (`hermes config set`): the plugin API has no setter."""
    try:
        done = subprocess.run([*ctx.hermes, "config", "set", f"plugins.entries.{ctx.plugin.id}.settings.{key}", value],
                              env=dict(ctx.environ), capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _interactive_setup(ctx: CliContext, redirect_uri_hint: str, *, open_browser: bool) -> str:
    """Walk the user through creating a Spotify developer app; keep the client id in the plugin's settings."""
    from .loopback import can_open_graphical_browser, is_remote_session

    print(
        f"\n{'=' * 70}\nSpotify first-time setup\n{'=' * 70}\n\n"
        "Spotify requires every user to register their own lightweight\n"
        "developer app. This takes about two minutes and only has to be\n"
        "done once per machine.\n\n"
        f"Full guide: {DOCS_URL}\n\n"
        "Steps:\n"
        f"  1. Opening {DASHBOARD_URL} in your browser...\n"
        "  2. Click 'Create app' and fill in:\n"
        "       App name:     anything (e.g. hermes-agent)\n"
        "       Description:  anything\n"
        f"       Redirect URI: {redirect_uri_hint}\n"
        "       API/SDK:      Web API\n"
        "  3. Agree to the terms, click Save.\n"
        "  4. Open the app's Settings page and copy the Client ID.\n"
        "  5. Paste it below.\n", flush=True)
    if open_browser and not is_remote_session(ctx.environ) and can_open_graphical_browser(ctx.environ):
        with suppress(Exception):
            webbrowser.open(DASHBOARD_URL)
    try:
        raw = input("Spotify Client ID: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise AuthError("Spotify setup cancelled.") from None
    if not raw:
        print(f"\nNo Client ID entered. See {DOCS_URL} for the full guide.")
        raise AuthError("Spotify setup cancelled: empty Client ID.")
    # Persist so later runs skip the wizard; only pin a NON-default redirect URI.
    saved = _save_setting(ctx, "client_id", raw)
    if redirect_uri_hint and redirect_uri_hint != DEFAULT_REDIRECT_URI:
        saved = _save_setting(ctx, "redirect_uri", redirect_uri_hint) and saved
    print("\nSaved the Client ID to the plugin's settings (plugins.entries.spotify.settings.client_id)\n" if saved
          else "\nCould not save the Client ID to the plugin's settings; it is kept with the login instead.\n")
    return raw


def login(ctx: CliContext, args: Any) -> None:
    """`hermes spotify login`: authorize in the browser, catch the redirect on the loopback listener,
    exchange the code (PKCE) and store the tokens. Raises AuthError when it cannot finish."""
    from .loopback import Listener, can_open_graphical_browser, is_remote_session, print_ssh_hint

    plugin = ctx.plugin
    existing = load_state(plugin)
    explicit_redirect = getattr(args, "redirect_uri", None)
    try:
        client = client_id(plugin, getattr(args, "client_id", None), existing)
    except AuthError:
        # No client id anywhere: the wizard instead of "HERMES_SPOTIFY_CLIENT_ID is required".
        client = _interactive_setup(ctx, explicit_redirect or DEFAULT_REDIRECT_URI,
                                    open_browser=not getattr(args, "no_browser", False))
    redirect = redirect_uri(plugin, explicit_redirect, existing)
    # A re-login keeps any scope the stored login asked for and adds the current defaults, so a
    # scope added in a plugin update (ugc-image-upload) is requested; an explicit --scope wins.
    scope = _scope_string(getattr(args, "scope", None) or f"{existing.get('scope') or ''} {DEFAULT_SCOPE}")
    accounts = accounts_base_url(plugin)
    timeout = getattr(args, "timeout", None)

    code_verifier = _pkce_code_verifier()
    state_nonce = uuid.uuid4().hex
    authorize_url = _authorize_url(client=client, redirect=redirect, scope=scope, state=state_nonce,
                                   code_challenge=_pkce_code_challenge(code_verifier), accounts=accounts)
    listener = Listener(redirect, plugin.data_dir / "loopback-tls")
    try:
        print(
            f"Starting Spotify PKCE login...\nClient ID: {client}\nRedirect URI: {redirect}\n"
            "Make sure this redirect URI is allow-listed in your Spotify app settings.\n\n"
            f"Open this URL to authorize Hermes:\n{authorize_url}\n\nFull setup guide: {DOCS_URL}\n")
        print_ssh_hint(redirect, ctx.environ, docs_url=DOCS_URL)
        if not getattr(args, "no_browser", False) and not is_remote_session(ctx.environ) \
                and can_open_graphical_browser(ctx.environ):
            try:
                opened = webbrowser.open(authorize_url)
            except Exception:
                opened = False
            print("Browser opened for Spotify authorization." if opened
                  else "Could not open the browser automatically; use the URL above.")
        sys.stdout.flush()
    except BaseException:
        listener.close()
        raise
    callback = listener.wait(float(timeout or 180.0))
    if callback.get("error"):
        raise AuthError(f"Spotify authorization failed: {callback.get('error_description') or callback['error']}")
    if callback.get("state") != state_nonce:
        raise AuthError("Spotify authorization failed: state mismatch.")

    payload = _token_post(
        accounts, {"client_id": client, "grant_type": "authorization_code", "code": str(callback.get("code") or ""),
                   "redirect_uri": redirect, "code_verifier": code_verifier},
        timeout_seconds=float(timeout or 20.0), what="token exchange", failed_code="spotify_token_exchange_failed",
        invalid_code="spotify_token_exchange_invalid",
        invalid_message="Spotify token response did not include an access_token.")
    state = _token_payload_to_state(payload, client=client, redirect=redirect, requested_scope=scope,
                                    api_base=api_base_url(plugin))
    with _locked(plugin):
        saved_to = save_state(plugin, state)
    print(f"Spotify login successful!\n  Auth state: {saved_to}\n  Docs: {DOCS_URL}")
