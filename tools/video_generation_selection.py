"""Which video backend the config selects, and whether any can run.

The ``video_gen`` config readers and the plugin provider registry lookup, shared by
``video_generation_tool``'s dispatch and by ``video_generate``'s availability check and schema
render, which must not import the tool module.
"""

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _read_video_gen_key(key: str) -> Optional[str]:
    """Return the stripped ``video_gen.<key>`` string from config.yaml, or None."""
    try:
        from hermes_cli.config import cfg_get, load_config
        value = cfg_get(load_config(), "video_gen", key)
    except Exception as exc:
        logger.debug("Could not read video_gen config: %s", exc)
        return None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _read_configured_video_provider() -> Optional[str]:
    return _read_video_gen_key("provider")


def _read_configured_video_model() -> Optional[str]:
    return _read_video_gen_key("model")


def _discovered_registry():
    """Import the provider registry after (idempotent) plugin discovery so user-installed plugins are visible."""
    from agent import video_gen_registry
    from hermes_cli.plugins import _ensure_plugins_discovered
    _ensure_plugins_discovered()
    return video_gen_registry, _ensure_plugins_discovered


def check_video_generation_requirements() -> bool:
    """True when at least one registered provider reports available."""
    registry_mod, _ = _discovered_registry()
    return any(_provider_call(p, "is_available", False) for p in registry_mod.list_providers())


def _resolve_active_provider():
    """Active provider or None; a miss forces a discovery refresh (sessions older than the plugin install)."""
    try:
        registry_mod, ensure_discovered = _discovered_registry()
        provider = registry_mod.get_active_provider()
        if provider is None:
            ensure_discovered(force=True)
            provider = registry_mod.get_active_provider()
        return provider
    except Exception as exc:
        logger.debug("video_gen provider resolution failed: %s", exc)
        return None


def _provider_call(provider: Any, method: str, default: Any) -> Any:
    """``provider.<method>()`` or ``default`` when it raises or returns a falsy value."""
    try:
        return getattr(provider, method)() or default
    except Exception:
        return default
