"""The profile's variables the Google code reads (main read them with `agent.secret_scope.get_secret`).

The plugin's entry points (`provider.py`) set `VARIABLES` from the plugin handle for the duration of one call, so
deeper code reads the calling profile's values without a handle threaded through main's signatures."""

from collections.abc import Mapping
from contextvars import ContextVar
from types import MappingProxyType

NAMES = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "HERMES_GOOGLE_DESKTOP_CONFIG_URL")
VARIABLES: ContextVar[Mapping[str, str]] = ContextVar("google_variables", default=MappingProxyType({}))


def get_secret(name: str) -> str:
    """The calling profile's value of *name* ("" when unset)."""
    return VARIABLES.get().get(name, "")
