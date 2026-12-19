"""The user-facing strings of the `hermes` command in the user's language.

Catalogs are the repository's `locales/<lang>.yaml` (nested keys, read as dotted ones), under the
profile's own `<home>/locales/<lang>.yaml` overlay, over English, over the bare key. The language is
`HERMES_LANGUAGE`, else `display.language`, else English; an alias or a regional tag (`german`,
`pt-BR`) names the catalog it means. A catalog is read once, when its first string is asked for.
"""

import random
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.core.paths import shipped_resources

DEFAULT = "en"
LOCALES = shipped_resources() / "locales"

_ALIASES = {
    "english": "en", "en-us": "en", "en-gb": "en",
    "chinese": "zh", "mandarin": "zh", "zh-cn": "zh", "zh-hans": "zh", "zh-sg": "zh",
    "traditional-chinese": "zh-hant", "traditional_chinese": "zh-hant", "zh-tw": "zh-hant", "zh-hk": "zh-hant",
    "zh-mo": "zh-hant", "japanese": "ja", "jp": "ja", "ja-jp": "ja",
    "german": "de", "deutsch": "de", "de-de": "de", "de-at": "de", "de-ch": "de",
    "spanish": "es", "español": "es", "espanol": "es", "es-es": "es", "es-mx": "es", "es-ar": "es",
    "french": "fr", "français": "fr", "france": "fr", "fr-fr": "fr", "fr-be": "fr", "fr-ca": "fr", "fr-ch": "fr",
    "ukrainian": "uk", "ukrainisch": "uk", "українська": "uk", "uk-ua": "uk", "ua": "uk",
    "turkish": "tr", "türkçe": "tr", "tr-tr": "tr", "afrikaans": "af", "af-za": "af",
    "korean": "ko", "한국어": "ko", "ko-kr": "ko", "italian": "it", "italiano": "it", "it-it": "it", "it-ch": "it",
    "irish": "ga", "gaeilge": "ga", "ga-ie": "ga", "portuguese": "pt", "português": "pt", "portugues": "pt",
    "pt-pt": "pt", "pt-br": "pt", "brazilian": "pt", "brasileiro": "pt", "russian": "ru", "русский": "ru",
    "ru-ru": "ru", "hungarian": "hu", "magyar": "hu", "hu-hu": "hu", "arabic": "ar", "العربية": "ar",
    "ar-sa": "ar", "ar-eg": "ar", "ar-ae": "ar", "ar-ma": "ar", "ar-dz": "ar",
}


def language_id(value: object, home: Path | None = None) -> str | None:
    """The catalog *value* names (a code, an alias or a regional tag), or None when none supplies it."""
    if not isinstance(value, str) or not value.strip():
        return None
    key = value.strip().lower().replace("_", "-")
    for candidate in (key, _ALIASES.get(key), key.split("-", 1)[0]):
        if candidate and _supplied(candidate, home):
            return candidate
    return None


def profile_language(home: Path | None, configured: object, environ: Mapping[str, str]) -> str:
    """The profile's language: `HERMES_LANGUAGE` when it is set (one no catalog supplies reads English,
    as on `main`, where the variable wins over config.yaml), else `display.language`, else English."""
    chosen = environ.get("HERMES_LANGUAGE")
    if chosen and chosen.strip():
        return language_id(chosen, home) or DEFAULT
    return language_id(configured, home) or DEFAULT


def _supplied(lang: str, home: Path | None) -> bool:
    return (LOCALES / f"{lang}.yaml").is_file() or (home is not None and (home / "locales" / f"{lang}.yaml").is_file())


class Strings:
    """`strings(key, **fields)`: the text of *key* in this language, `str.format`ted with *fields*
    (the unformatted text when the fields do not fit it)."""

    def __init__(self, language: str = DEFAULT, home: Path | None = None) -> None:
        self.language = language
        self._home = home
        self._catalogs: dict[str, dict[str, str]] = {}

    @classmethod
    def for_profile(cls, home: Path, config: Mapping[str, Any], environ: Mapping[str, str]) -> Strings:
        display = config.get("display")
        return cls(profile_language(home, display.get("language") if isinstance(display, Mapping) else None,
                                    environ), home)

    def __call__(self, key: str, **fields: object) -> str:
        text = self.get(key)
        if text is None:
            return key
        if not fields:
            return text
        try:
            return text.format(**fields)
        except (KeyError, IndexError, ValueError):
            return text

    def get(self, key: str) -> str | None:
        """The text of *key*, or None when no catalog has it."""
        text = self._catalog(self.language).get(key)
        if text is None and self.language != DEFAULT:
            text = self._catalog(DEFAULT).get(key)
        return text

    def surface(self, name: str) -> dict[str, str]:
        """A client's own catalog in this language (`locales/<lang>.<name>.yaml`, flat dotted keys with `{0}`
        placeholders, `main`'s TUI and desktop packs), under the profile's overlay; empty in English, whose words
        the client carries."""
        if self.language == DEFAULT:
            return {}
        merged = _read(LOCALES / f"{self.language}.{name}.yaml")
        if self._home is not None:
            merged.update(_read(self._home / "locales" / f"{self.language}.{name}.yaml"))
        return merged

    def random_numbered(self, prefix: str, width: int, rng: random.Random | None = None) -> str:
        """Choose from contiguous numbered messages. Partial translations use English per item."""
        english = self if self.language == DEFAULT else Strings()
        keys = []
        for index in range(1, 10_000):
            key = f"{prefix}{index:0{width}d}"
            if english.get(key) is None:
                break
            keys.append(key)
        return self((rng or random).choice(keys)) if keys else ""

    def random_tip(self, rng: random.Random | None = None) -> str:
        return self.random_numbered("tips.t", 3, rng)

    def _catalog(self, lang: str) -> dict[str, str]:
        if lang not in self._catalogs:
            merged = _read(LOCALES / f"{lang}.yaml")
            if self._home is not None:
                merged.update(_read(self._home / "locales" / f"{lang}.yaml"))
            self._catalogs[lang] = merged
        return self._catalogs[lang]


def _read(path: Path) -> dict[str, str]:
    from hermes.core.config import yaml

    try:
        tree = yaml.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return {}
    flat: dict[str, str] = {}
    _flatten(tree, "", flat)
    return flat


def _flatten(node: object, prefix: str, out: dict[str, str]) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            _flatten(value, f"{prefix}{key}.", out)
    elif isinstance(node, str):
        out[prefix[:-1]] = node
