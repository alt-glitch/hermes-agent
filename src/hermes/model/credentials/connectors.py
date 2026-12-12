"""Nous connector identity. Discovery only inspects the selected profile. An explicit
setup can claim a guest through the existing free-tier flow. Refreshing an account
uses the same locked, rotating grant as inference.
"""

import os
import stat
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from hermes.core.config.env import EnvFile
from hermes.core.endpoint import Endpoint
from hermes.core.home import account_home
from hermes.core.json import as_object, to_json
from hermes.core.profiles.ownership import marker
from hermes.core.secret import Secret
from hermes.core.units import epoch_seconds
from hermes.model.credentials.login import free_tier, nous
from hermes.model.credentials.oauth import (
    GrantRef,
    Places,
    Post,
    RefreshError,
    jwt_claims,
    jwt_expiry,
    refresh,
    urllib_post,
)
from hermes.model.credentials.store import AuthStore, epoch


class Unavailable(Exception):
    """A user-facing refusal, never a transport payload."""


@dataclass(frozen=True, slots=True)
class Access:
    portal: str
    token: Secret
    gateway: str
    gateway_only: bool = False


def _gateway(env: Mapping[str, str]) -> str:
    scheme = env.get("TOOL_GATEWAY_SCHEME", "").strip().lower() or "https"
    domain = env.get("TOOL_GATEWAY_DOMAIN", "").strip().strip("/") or "nousresearch.com"
    explicit = env.get("CONNECTOR_GATEWAY_URL", "").strip().rstrip("/")
    origin = explicit or f"{scheme}://connector-gateway.{domain}"
    try:
        target = urlsplit(origin)
        local = target.hostname in {"localhost", "127.0.0.1", "::1"}
        if ((target.scheme == "https" or (target.scheme == "http" and local)) and target.hostname
                and target.username is None and not target.path and not target.query and not target.fragment
                and target.port != 0):
            return Endpoint.parse(origin).url
    except ValueError:
        pass
    raise Unavailable("The connector gateway origin is invalid.")


def _owner_env(path: Path) -> EnvFile:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return EnvFile.parse(b"")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Unavailable("Cannot verify the default profile's connector settings.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        if not os.path.samestat(info, os.fstat(source.fileno())):
            raise Unavailable("The default profile's connector settings changed. Try again.")
        return EnvFile.parse(source.read())


def _owner_settings(root: Path, state: Mapping[str, object], portal: str, gateway: str) -> dict[str, str]:
    """A named profile can override its own gateway, but not where the root's token goes.

    Only file-local settings are authoritative. The ambient environment may
    already include overrides from the profile borrowing this login.
    """
    if marker(root):
        raise Unavailable("The default profile runs elsewhere. Sign in to this profile to connect apps.")
    settings = _owner_env(root / ".env")
    local = settings.local_values()
    routes = {"CONNECTOR_GATEWAY_URL", "TOOL_GATEWAY_SCHEME", "TOOL_GATEWAY_DOMAIN", "HERMES_SHARED_AUTH_DIR"}
    issued = state.get("portal_base_url") or nous.PORTAL
    if (routes.intersection(settings.raw.keys() - local.keys()) or _gateway(local) != gateway
            or not isinstance(issued, str) or Endpoint.parse(issued).origin != Endpoint.parse(portal).origin):
        raise Unavailable("Use the default profile's connector gateway and Portal or sign in to this profile.")
    return local


def _held(state: Mapping[str, object]) -> str:
    now = time.time() + 60
    slots = (state, state.get("connectors_token") if free_tier.is_guest(state) else None)
    for slot in slots:
        if isinstance(slot, Mapping) and isinstance(token := slot.get("access_token"), str) and token:
            until = epoch(slot.get("expires_at")) or jwt_expiry(token)
            if until is None or until > now:
                return token
    return ""


def _enabled(state: Mapping[str, object], allow_guest: bool) -> bool:
    if free_tier.is_guest(state):
        return allow_guest
    token = state.get("access_token")
    return isinstance(token, str) and jwt_claims(token).get("managed_tools") is True


def _portal(state: Mapping[str, object], environ: Mapping[str, str]) -> str:
    try:
        return free_tier.portal(state, environ)
    except ValueError as error:
        raise Unavailable("The Nous Portal origin is invalid.") from error


@dataclass(frozen=True, slots=True)
class Identity:
    home: Path
    environ: Mapping[str, str] = field(repr=False)
    platform: str
    allow_guest: bool = True

    @property
    def override(self) -> str:
        return self.environ.get("TOOL_GATEWAY_USER_TOKEN", "").strip()

    def available(self) -> bool:
        if self.override:
            return True
        snapshot = AuthStore.at(self.home).read()
        return not snapshot.corrupt and _enabled(snapshot.provider_state("nous") or {}, self.allow_guest)

    def public_portal(self) -> str:
        return _portal({}, self.environ)

    def pending(self) -> bool:
        if not self.allow_guest or self.override:
            return False
        snapshot = AuthStore.at(self.home).read()
        return not snapshot.corrupt and snapshot.provider_state("nous") is None

    def access(self, *, claim: bool = False, post: Post = urllib_post) -> Access:
        """Read fresh per operation. A gateway override is never a Portal credential."""
        gateway = _gateway(self.environ)
        if self.override:
            return Access("", Secret(self.override), gateway, gateway_only=True)
        user = self.environ.get("HOME") or self.environ.get("USERPROFILE")
        places = Places(self.home, Path(user) if user else self.home, self.environ)
        store = AuthStore.at(self.home)
        snapshot = store.read()
        if snapshot.corrupt:
            raise Unavailable("Repair this profile's auth.json before connecting an app.")
        state = snapshot.provider_state("nous")
        try:
            if state is None and claim and self.allow_guest:
                _portal({}, self.environ)
                state = free_tier.claim(store, places, post, free_tier.Client.installed(self.platform),
                                        now=epoch_seconds(time.time()), welcome_claim=False)
                # The claim may have found a login created by a different process.
                snapshot = store.read()
                if snapshot.corrupt or snapshot.provider_state("nous") != state:
                    raise Unavailable("The account changed during setup. Try connecting again.")
            if not state or not _enabled(state, self.allow_guest):
                raise Unavailable("Hosted connectors are not available in this session.")
            portal = _portal(state, self.environ)
            borrowed = snapshot.borrows("nous")
            if borrowed:
                assert store.lender is not None
                root = store.lender.path.parent
                owner = _owner_settings(root, state, portal, gateway)
                places = Places(root, account_home(owner), owner)
            if token := _held(state):
                return Access(portal, Secret(token), gateway)
            if not free_tier.is_guest(state):
                with store.lock():
                    current = store.read()
                    if current.borrows("nous") != borrowed or current.provider_state("nous") != state:
                        raise Unavailable("The account changed during setup. Try connecting again.")
                    spec = replace(nous.SPEC, build=partial(nous.refresh_requests, origin=portal)) if borrowed else None
                    renewed = refresh(store, GrantRef("nous"), post, places=places, spec=spec)
                if jwt_claims(renewed.access_token).get("managed_tools") is True:
                    return Access(portal, Secret(renewed.access_token), gateway)
                raise Unavailable("Hosted connectors are not enabled for this account.")
            source = state.get("anon_token")
            if not isinstance(source, str) or not source:
                raise Unavailable("Sign in to Nous Portal to use hosted connectors.")
            exchanged = free_tier.exchange(post, portal, source, free_tier.Client.installed(self.platform),
                                          places.environ, purpose="connectors")

            def install(document: dict[str, object]) -> None:
                providers = as_object(document.get("providers"))
                current = as_object(providers.get("nous")) if providers else None
                if (not current or not free_tier.is_guest(current) or current.get("anon_token") != source
                        or _portal(current, self.environ) != portal):
                    raise Unavailable("The account changed during setup. Try connecting again.")
                updated: dict[str, object] = dict(current)
                free_tier.apply_exchange(updated, exchanged, places.environ, epoch_seconds(time.time()))
                assert providers is not None
                providers["nous"] = to_json(updated)

            # An exchange refreshes a login. Keep borrowed claims in the
            # lender's store, just as for the paid account refresh above.
            with store.lock():
                if store.read().borrows("nous") != snapshot.borrows("nous"):
                    raise Unavailable("The account changed during setup. Try connecting again.")
                store.holder("nous").transact(install)
            return Access(portal, Secret(str(exchanged["access_token"])), gateway)
        except (RefreshError, free_tier.Refused, OSError, ValueError) as exc:
            raise Unavailable("Could not refresh the Nous account. Check authentication and try again.") from exc
