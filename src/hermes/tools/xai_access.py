"""Offline xAI credential selection for video, images, web and X search.

The model credential store owns profile lending, expiry and retired keys. A tool list never refreshes a
login. Only execution may refresh the selected grant.
"""

import os
from collections.abc import Mapping

from hermes.core.endpoint import Endpoint
from hermes.model import AuthStore, Credential, catalog
from hermes.model.credentials import credential_for


def select(home: str | os.PathLike[str], environ: Mapping[str, str], *, metered: bool) -> Credential | None:
    """X Search prefers a metered API key. The other endpoints prefer the user's subscription."""
    store = AuthStore.at(home)
    if (not store.path.is_file() and (store.lender is None or not store.lender.path.is_file())
            and not environ.get("XAI_API_KEY", "").strip()):
        return None
    auth = store.read()
    order = ("xai", "xai-oauth") if metered else ("xai-oauth", "xai")
    for provider in order:
        endpoint = Endpoint.parse(catalog().providers[provider].base_url)
        if found := credential_for(auth, provider, endpoint, environ):
            return found
    return None


def present(environ: Mapping[str, str], home: str | os.PathLike[str]) -> bool:
    return select(home, environ, metered=True) is not None
