"""Keyless Microsoft Entra ID tokens for Azure Foundry (`model.auth_mode: entra_id`), through azure-identity (the
`azure-identity` extra, `main`'s `agent/azure_identity_adapter.py`). Imported only for such a route.

The credential is the profile's own, built from its environment: `AZURE_TENANT_ID` + `AZURE_CLIENT_ID` with
`AZURE_CLIENT_SECRET` (a service principal) or `AZURE_FEDERATED_TOKEN_FILE` (workload identity); `AZURE_CLIENT_ID`
alone names the host's user-assigned managed identity. With none of them, `DefaultAzureCredential`'s chain
(environment, workload and managed identity, the Azure CLI, azd, PowerShell; never the interactive browser), except
in a gateway's non-launch profile: there the chain would mint the host's identity for that profile's endpoint, and
it is refused with `main`'s text (`_AMBIENT_CHAIN_REFUSAL`); the gateway keeps no process AZURE_* there either. One
credential per profile identity; azure-identity caches and refreshes its tokens. No token is written anywhere.
"""

from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any, Final

import azure.identity as ai
from azure.core.exceptions import AzureError

from hermes.core.environ import SERVED_PROFILE, read
from hermes.model.errors import ModelError, classify
from hermes.model.types import ENTRA_SCOPE

NAMES: Final = ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET", "AZURE_FEDERATED_TOKEN_FILE")
AMBIENT_REFUSED: Final = (
    "Entra ID auth is refused for this profile: it sets no AZURE_* credential of its own, and under "
    "multiplexed profiles the ambient DefaultAzureCredential chain (process env, az CLI caches, host "
    "managed identity) mints the LAUNCH profile's identity, which would be sent to this profile's "
    "base_url. Set AZURE_TENANT_ID + AZURE_CLIENT_ID + AZURE_CLIENT_SECRET or "
    "AZURE_FEDERATED_TOKEN_FILE in this profile's own config; AZURE_CLIENT_ID alone selects the "
    "host's user-assigned managed identity.")
NO_LIBRARY: Final = ("The 'azure-identity' package is required for Azure AI Foundry Entra ID authentication. "
                     "Run: pip install 'hermes-agent[azure-identity]'")


def token(environ: Mapping[str, str], scope: str = ENTRA_SCOPE) -> str:
    """A bearer token for *scope* from this profile's credential. Raises `ModelError` (401) with Azure AD's reason."""
    try:
        tenant, client, secret, token_file = ((environ.get(name) or "").strip() for name in NAMES)
        credential = _credential(tenant, client, secret, Path(token_file) if token_file else None,
                                 served=read(environ, SERVED_PROFILE) is not None)
        return credential.get_token(scope or ENTRA_SCOPE).token
    except AzureError as error:
        raise ModelError(classify(401, f"Microsoft Entra ID token request failed: {error}")) from error


@cache
def _credential(tenant: str, client: str, secret: str, token_file: Path | None, *, served: bool) -> Any:
    if tenant and client and secret:
        return ai.ClientSecretCredential(tenant, client, secret)
    if tenant and client and token_file is not None:
        return ai.WorkloadIdentityCredential(tenant_id=tenant, client_id=client, token_file_path=str(token_file))
    if client and not tenant:
        return ai.ManagedIdentityCredential(client_id=client)
    if served:   # the chain would mint the host's (the launch profile's) identity for this profile's endpoint
        raise ModelError(classify(401, AMBIENT_REFUSED))
    return ai.DefaultAzureCredential()
