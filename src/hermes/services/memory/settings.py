"""The `memory` section of a profile's config, parsed once: the built-in switches and the external provider.

Values are read as the runtime reads them (one truth table for booleans); a section that is not a
mapping reads as the defaults. A provider's own settings are kept only as the text `status` shows.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NewType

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
        pairs = tuple((str(k), _shown(str(k), v)) for k, v in own.items()) if isinstance(own, dict) else ()
        return cls(
            provider,
            parse_bool(memory.get("memory_enabled"), True),
            parse_bool(memory.get("user_profile_enabled"), True),
            pairs,
        )


def _shown(key: str, value: object) -> str:
    from hermes.core.redact import is_secret_field_name, mask_secret

    return mask_secret(str(value)) if is_secret_field_name(key) and value else str(value)
