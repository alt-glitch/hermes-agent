"""The `memory` section of a profile's config, parsed once: the built-in switches and the external provider.

Values are read as the runtime reads them (one truth table for booleans); a section that is not a
mapping reads as the defaults. A provider's own settings are kept only as the text `status` shows.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NewType

from hermes.core.redact import REDACT_WALK_DEPTH_MARKER, REDACT_WALK_MAX_DEPTH, is_secret_field_name, mask_secret
from hermes.core.scalars import parse_bool

ProviderName = NewType("ProviderName", str)  # `memory.provider`: a plugin's name, "" for built-in only


@dataclass(frozen=True, slots=True)
class MemorySettings:
    provider: ProviderName
    memory_enabled: bool
    user_profile_enabled: bool
    shown_settings: tuple[tuple[str, str], ...]  # `memory.<provider>` in file order, secret-named values masked

    @classmethod
    def parse(cls, tree: Mapping[str, Any]) -> MemorySettings:
        section = tree.get("memory")
        memory: Mapping[str, Any] = section if isinstance(section, dict) else {}
        provider = ProviderName(str(memory.get("provider") or ""))
        own = memory.get(provider) if provider else None
        pairs = tuple((str(k), str(_shown(str(k), v))) for k, v in own.items()) if isinstance(own, dict) else ()
        return cls(
            provider,
            parse_bool(memory.get("memory_enabled"), True),
            parse_bool(memory.get("user_profile_enabled"), True),
            pairs,
        )


def _shown(key: str, value: object, depth: int = 0) -> object:
    """Mask before rendering. A credential may be a list or appear inside a list of accounts."""
    if depth > REDACT_WALK_MAX_DEPTH:
        return REDACT_WALK_DEPTH_MARKER
    if is_secret_field_name(key) and value is not None:
        return "***" if isinstance(value, (dict, list)) else mask_secret(str(value))
    if isinstance(value, dict):
        return {k: _shown(str(k), v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_shown("", item, depth + 1) for item in value]
    return value
