"""Nous connector identity. Discovery only inspects the selected profile. An explicit
setup can claim a guest through the existing free-tier flow. Refreshing an account
uses the same locked, rotating grant as inference.
"""

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core.json import as_object, to_json
from hermes.core.secret import Secret
from hermes.core.units import epoch_seconds
from hermes.model.credentials.login import free_tier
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
    gateway_only: bool = False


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
        if self.override:
            return Access("", Secret(self.override), gateway_only=True)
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
            if not state or not _enabled(state, self.allow_guest):
                raise Unavailable("Hosted connectors are not available in this session.")
            portal = _portal(state, self.environ)
            if token := _held(state):
                return Access(portal, Secret(token))
            if not free_tier.is_guest(state):
                renewed = refresh(store, GrantRef("nous"), post, places=places)
                if jwt_claims(renewed.access_token).get("managed_tools") is True:
                    return Access(portal, Secret(renewed.access_token))
                raise Unavailable("Hosted connectors are not enabled for this account.")
            source = state.get("anon_token")
            if not isinstance(source, str) or not source:
                raise Unavailable("Sign in to Nous Portal to use hosted connectors.")
            exchanged = free_tier.exchange(post, portal, source, free_tier.Client.installed(self.platform),
                                          self.environ, purpose="connectors")

            def install(document: dict[str, object]) -> None:
                providers = as_object(document.get("providers"))
                current = as_object(providers.get("nous")) if providers else None
                if (not current or not free_tier.is_guest(current) or current.get("anon_token") != source
                        or _portal(current, self.environ) != portal):
                    raise Unavailable("The account changed during setup. Try connecting again.")
                updated: dict[str, object] = dict(current)
                free_tier.apply_exchange(updated, exchanged, self.environ, epoch_seconds(time.time()))
                assert providers is not None
                providers["nous"] = to_json(updated)

            # An exchange refreshes a login. Keep borrowed claims in the
            # lender's store, just as for the paid account refresh above.
            with store.lock():
                if store.read().borrows("nous") != snapshot.borrows("nous"):
                    raise Unavailable("The account changed during setup. Try connecting again.")
                store.holder("nous").transact(install)
            return Access(portal, Secret(str(exchanged["access_token"])))
        except (RefreshError, free_tier.Refused, OSError, ValueError) as exc:
            raise Unavailable("Could not refresh the Nous account. Check authentication and try again.") from exc
