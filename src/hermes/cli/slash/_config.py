"""The choices a command saves to the profile's config.yaml, and the ones it reads back fresh (a
choice saved earlier in this chat counts, the config the session started with does not see it)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.cli.slash.reply import Host


def save(host: Host, path: tuple[str, ...], value: Any) -> bool:
    """Write *value* at *path* in config.yaml; False when the file cannot be written."""
    from hermes.core.config.store import ConfigStore, Unreadable

    try:
        ConfigStore(host.home.path).set(path, value)
    except (OSError, ValueError, Unreadable):
        return False
    return True


def current(host: Host, path: tuple[str, ...], default: Any) -> Any:
    """The value at *path* as config.yaml holds it now, else *default*."""
    from hermes.core.config.store import ConfigStore, Unreadable

    try:
        node: Any = ConfigStore(host.home.path).user()
    except (OSError, ValueError, Unreadable):
        return default
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node
