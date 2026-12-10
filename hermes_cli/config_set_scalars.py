"""``hermes config set`` words that a string setting still reads as booleans; every other scalar
is typed by ``hermes_core.config.schema.parse_value``."""

from typing import Optional

# String-valued settings whose documented values still include the legacy YAML booleans
# (``updates.pre_update_backup``: true -> full, false -> off). ``config set`` writes ``true``/``false``
# there as booleans, not as the quoted strings the YAML writer would otherwise emit (#137183).
_LEGACY_BOOLEAN_CONFIG_KEYS = frozenset({"updates.pre_update_backup"})


def _legacy_boolean_word(key: str, value: str) -> Optional[bool]:
    """``True``/``False`` for a literal ``true``/``false`` on a :data:`_LEGACY_BOOLEAN_CONFIG_KEYS`
    key, else None. Only those two words: mode names (``off``, ``quick``), the other YAML 1.1
    boolean spellings (``on``, ``yes``, ``no``) and ``null`` stay the strings they were."""
    word = value.strip().lower() if key in _LEGACY_BOOLEAN_CONFIG_KEYS else None
    return {"true": True, "false": False}.get(word) if word else None
