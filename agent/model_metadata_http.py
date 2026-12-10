"""Compatibility re-exports: the probe transport lives in :mod:`providers.metadata.transport`."""

from providers.metadata.transport import is_offline, offline, offline_config, resolve_verify

__all__ = ["is_offline", "offline", "offline_config", "resolve_verify"]
