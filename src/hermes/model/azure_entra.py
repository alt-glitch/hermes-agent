"""Keyless Microsoft Entra ID tokens for Azure Foundry (`model.auth_mode: entra_id`), through azure-identity (the
`azure-identity` extra, `main`'s `agent/azure_identity_adapter.py`).

The credential is the profile's own, built from its environment: `AZURE_TENANT_ID` + `AZURE_CLIENT_ID` with
`AZURE_CLIENT_SECRET` (a service principal) or `AZURE_FEDERATED_TOKEN_FILE` (workload identity); `AZURE_CLIENT_ID`
alone names the host's user-assigned managed identity. With none of them, `DefaultAzureCredential`'s chain
(environment, workload and managed identity, the Azure CLI, azd, PowerShell; never the interactive browser), except
when the process holds an `AZURE_*` credential the profile does not: that identity is another profile's, and `main`
refuses to send it to this profile's endpoint. Credentials are kept per profile identity; azure-identity caches
and refreshes their tokens. No token is written anywhere.
"""

import logging
import os
import threading
from collections.abc import Mapping
from typing import Any, Final

log = logging.getLogger("hermes.model.entra")

SCOPE: Final = "https://ai.azure.com/.default"   # Foundry's inference scope for every endpoint shape
NAMES: Final = ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET", "AZURE_FEDERATED_TOKEN_FILE")
NO_LIBRARY: Final = ("The 'azure-identity' package is required for Azure AI Foundry Entra ID authentication. "
                     "Run: pip install 'hermes-agent[azure-identity]'")
BORROWED: Final = (
    "Entra ID auth is refused for this profile: it sets no AZURE_* credential of its own, and under "
    "multiplexed profiles the ambient DefaultAzureCredential chain (process env, az CLI caches, host "
    "managed identity) mints the LAUNCH profile's identity, which would be sent to this profile's "
    "base_url. Set AZURE_TENANT_ID + AZURE_CLIENT_ID + AZURE_CLIENT_SECRET or "
    "AZURE_FEDERATED_TOKEN_FILE in this profile's own config; AZURE_CLIENT_ID alone selects the "
    "host's user-assigned managed identity.")

_lock = threading.Lock()
_credentials: dict[tuple[str, ...], Any] = {}


class EntraUnavailable(Exception):
    """No token: azure-identity missing, a borrowed identity refused, or the chain failed (the text says which)."""


def token(environ: Mapping[str, str], scope: str = SCOPE) -> str:
    """A bearer token for *scope* from this profile's credential. Raises `EntraUnavailable`."""
    try:
        from azure.core.exceptions import AzureError
    except ImportError as error:
        raise EntraUnavailable(NO_LIBRARY) from error
    identity = tuple((environ.get(name) or "").strip() for name in NAMES)
    with _lock:
        credential = _credentials.get(identity)
    if credential is None:
        credential = _build(environ, *identity)
        with _lock:
            credential = _credentials.setdefault(identity, credential)
    try:
        return credential.get_token(scope or SCOPE).token
    except AzureError as error:
        raise EntraUnavailable(f"Microsoft Entra ID token request failed: {error}") from error


def _build(environ: Mapping[str, str], tenant: str, client: str, secret: str, token_file: str) -> Any:
    try:
        import azure.identity as ai
    except ImportError as error:
        raise EntraUnavailable(NO_LIBRARY) from error
    if tenant and client and secret:
        return ai.ClientSecretCredential(tenant, client, secret)
    if tenant and client and token_file:
        return ai.WorkloadIdentityCredential(tenant_id=tenant, client_id=client, token_file_path=token_file)
    if client and not tenant:
        return ai.ManagedIdentityCredential(client_id=client)
    if any(os.environ.get(name) and os.environ.get(name) != environ.get(name) for name in NAMES):
        # the process's identity, not this profile's
        raise EntraUnavailable(BORROWED)
    return ai.DefaultAzureCredential()
