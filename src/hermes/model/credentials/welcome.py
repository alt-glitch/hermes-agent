"""The last-resort Nous welcome route. A claim is never a bearer key.

Route inspection is local. Only a request about to go to the welcome host
may exchange the saved claim for a short-lived inference token. A refused
exchange cannot create a new identity or overwrite a later sign-in.
"""

import time
from collections.abc import Mapping
from typing import Any

from hermes.core import units
from hermes.core.endpoint import Endpoint
from hermes.core.secret import Secret
from hermes.model.credentials.login import free_tier, nous
from hermes.model.credentials.oauth import Post
from hermes.model.credentials.query import Credential, CredentialKind
from hermes.model.credentials.store import AuthSnapshot, AuthStore, fingerprint

ENDPOINT = Endpoint.parse(nous.WELCOME)
MODEL = free_tier.MODEL


def _claim(state: Mapping[str, object] | None, config: Mapping[str, object]) -> str:
    if not state or not free_tier.free_inference_active(state, config):
        return ""
    token = state.get("anon_token")
    return token if isinstance(token, str) and token.startswith("anon_") else ""


def _cached(state: Mapping[str, object], now: units.EpochSeconds) -> str:
    token = state.get("access_token")
    if isinstance(token, str) and token and nous.invoke_problem(token, state, now) is None:
        return token
    return ""


def credential(auth: AuthSnapshot, config: Mapping[str, object]) -> Credential | None:
    state = auth.provider_state("nous")
    if not state or not (token := _claim(state, config)):
        return None
    secret = Secret(_cached(state, units.epoch_seconds(time.time())))
    return Credential(CredentialKind.WELCOME, "nous", secret, ENDPOINT.origin, fingerprint(token))


def access(store: AuthStore, selected: Credential, config: Mapping[str, object], environ: Mapping[str, str],
           post: Post, *, now: units.EpochSeconds, rejected: str = "") -> Secret:
    """The short-lived key for this claim, renewing once if our last key was refused."""
    with store.lock():
        state = store.read().provider_state("nous")
        token = _claim(state, config)
        if not state or not token or fingerprint(token) != selected.source:
            raise free_tier.Refused(free_tier.SIGNIN_REQUIRED)
        current = _cached(state, now)
        if current and current != rejected:
            return Secret(current)
        reply = free_tier.exchange(post, free_tier.portal(state, environ), token,
                                   free_tier.Client.installed("cli"), environ)

        def save(doc: dict[str, Any]) -> Secret:
            providers = doc.get("providers")
            active = providers.get("nous") if isinstance(providers, dict) else None
            if not isinstance(active, dict) or _claim(active, config) != token:
                raise free_tier.Refused(free_tier.SIGNIN_REQUIRED)
            free_tier.apply_exchange(active, reply, environ, now)
            bearer = _cached(active, now)
            if not bearer or bearer != reply["access_token"]:
                raise free_tier.Refused(free_tier.SERVER_ERROR)
            return Secret(bearer)

        # A cached bearer belongs beside the original claim. Installing the
        # updated login locally would turn a loan into a copy of that claim.
        return store.holder("nous").transact(save)
