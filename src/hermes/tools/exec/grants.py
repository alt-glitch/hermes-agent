"""Names a terminal or code tool may request in addition to the child allowlist."""

import re
from collections.abc import Iterable, Iterator, Mapping
from functools import cache
from typing import TYPE_CHECKING

from hermes.core.config import layers, schema
from hermes.core.config.env import NAME, write_denied
from hermes.core.config.env_settings import registered_names
from hermes.model import providers

if TYPE_CHECKING:
    from hermes.core.config.store import Config

# Credentials read outside the model and config catalogs, including backend clients and secret sources.
_INTERNAL = frozenset({
    "ANTHROPIC_AUTH_TOKEN", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
    "AWS_SECURITY_TOKEN", "AWS_BEARER_TOKEN_BEDROCK", "BWS_ACCESS_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
    "DAYTONA_API_KEY", "GH_TOKEN", "GITHUB_APP_ID", "GITHUB_APP_INSTALLATION_ID", "GITHUB_APP_PRIVATE_KEY_PATH",
    "GOOGLE_APPLICATION_CREDENTIALS", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "OP_SERVICE_ACCOUNT_TOKEN",
    "OSC7577_TOKEN", "TOOL_GATEWAY_USER_TOKEN", "VERCEL_OIDC_TOKEN", "VERCEL_TOKEN", "VERTEX_CREDENTIALS_PATH",
    "VOICE_TOOLS_OPENAI_KEY",
})
_POINTERS = frozenset({"key_env", "api_key_env", "token_env", "secret_env", "password_env"})
_POOL = re.compile(r"_\d+$")


@cache
def _reserved() -> frozenset[str]:
    names = set(_INTERNAL)
    names.update(registered_names())
    for provider in providers():
        names.update(provider.keys, provider.shaped_keys)
        names.add(provider.base_url_env)
    return frozenset(name.upper() for name in names if name)


def _declared(node: object) -> Iterator[str]:
    """Settings may point to a variable directly or refer to one in a credential value."""
    if isinstance(node, Mapping):
        for key, value in node.items():
            if isinstance(key, str):
                field = key.lower().replace("-", "_")
                # `secrets.bitwarden.access_token_env`, `secrets.onepassword.service_account_token_env`: a source's
                # renamed bootstrap token, the one that unlocks every other secret (main's Tier 1).
                if (field in _POINTERS or field.endswith("_token_env")) and isinstance(value, str):
                    yield value.strip()
                if field in schema.SECRET_LEAVES or field.endswith(("_token", "_secret", "_api_key", "_password")):
                    yield from layers.refs(value)
            yield from _declared(value)
    elif isinstance(node, (list, tuple)):
        for entry in node:
            yield from _declared(entry)


def permitted(names: Iterable[str], config: Config) -> tuple[str, ...]:
    """Keep explicit third-party grants, excluding Hermes credentials and their numbered pool entries."""
    reserved = _reserved().union(name.upper() for tree in (config.user, config.data) for name in _declared(tree))
    accepted = []
    for name in names:
        if not isinstance(name, str) or not NAME.fullmatch(name) or write_denied(name):
            continue
        upper = name.upper()
        if upper.startswith(("HERMES_", "AUXILIARY_", "GATEWAY_", "BUZZ_")):
            continue
        if upper not in reserved and _POOL.sub("", upper) not in reserved:
            accepted.append(name)
    return tuple(accepted)
