"""Exact values applied from external secret sources (Bitwarden, 1Password, command sources, ...)
and the sudo password, registered per profile so every redaction masks them by value.

The shape rules cannot recognise an arbitrary vault value (a ``DATABASE_URL``, an opaque field), so
``hermes_cli.env_loader`` publishes each home's applied values here. Keyed by ``hermes_home_key``
so a multiplex gateway never masks profile B's output with profile A's values, and by publisher
``origin`` so the terminal tool's sudo password survives a secret-source re-pull. A publish
replaces that origin's set. Memory only: never persisted or logged.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from hermes_core.redact import Mode, RedactPolicy, Redactor, key_has_secret_keyword
from hermes_core.redact.vocab import has_password_keyword, is_glued_credential_env

REDACTED_SECRET_SOURCE_VALUE = "«redacted:secret-source»"
SECRET_SOURCES_ORIGIN = "secret-sources"
# A registered value becomes an unanchored substring scrub of every later result, so ordinary
# config a bulk source also supplies (``AWS_REGION=eu-central-1``) must not register: a value
# registers when its name is secret-named, it has a credential shape, or it is multi-line.
_MIN_VALUE_CHARS = 8
# A publisher that knows its value is a credential (the sudo password) may go this low.
MIN_KNOWN_SECRET_CHARS = 4
# Under a secret name, a single dictionary word or a lowercase hostname is a setting about the
# credential (``AUTH_MODE=password``), not the credential; ``*PASSWORD`` names keep any value.
_PLAIN_WORD_OR_HOST = re.compile(r"[A-Za-z][a-z]*|[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_PEM_ARMOR = "-----BEGIN "
_SECRET_LINE = re.compile(r"[A-Za-z0-9+/=]{16,}")
_SHAPES = Redactor()
_FORCE = Mode(force=True)
_EXACT_ONLY = RedactPolicy(enabled=False)

# (home key, origin) -> registered exact forms, longest first.
_VALUES_BY_HOME: dict[tuple[str, str], tuple[str, ...]] = {}
_LOCK = threading.Lock()


def _worth_registering(name: str, value: str, min_chars: int = _MIN_VALUE_CHARS) -> bool:
    stripped = value.strip()
    if len(stripped) < min_chars:
        return False
    if "\n" in stripped or _SHAPES.redact(stripped, _FORCE) != stripped:
        return True
    if has_password_keyword(name) or is_glued_credential_env(name):
        return True
    return key_has_secret_keyword(name) and not _PLAIN_WORD_OR_HOST.fullmatch(stripped)


def _pem_texts(value: str) -> list[str]:
    """``value`` and each PEM-bearing string inside it when it is JSON (a service-account key)."""
    texts = [value] if _PEM_ARMOR in value else []
    if _PEM_ARMOR in value and "\\n" in value:
        try:
            stack = [json.loads(value)]
        except ValueError:
            stack = [value.replace("\\n", "\n")]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, str) and _PEM_ARMOR in item:
                texts.append(item)
                if "\\n" in item:
                    texts.append(item.replace("\\r\\n", "\n").replace("\\n", "\n"))
    return texts


def _exact_forms(values: dict[str, str], min_chars: int) -> tuple[str, ...]:
    """Each value as printed (stripped, joined lines) and, for a PEM key, each body line, which
    line-oriented output (``sed -n 2,4p``) leaves on its own. JSON-escaped spellings are matched by
    the redactor's decoded view."""
    exact: dict[str, None] = {}
    for name, value in values.items():
        if not _worth_registering(name, value, min_chars):
            continue
        exact[value] = exact[value.strip()] = None
        if "\n" in value or "\r" in value:
            joined = value.replace("\r", "").replace("\n", "")
            if len(joined) >= _MIN_VALUE_CHARS * 2:  # ``us\neu`` -> ``useu`` would mask ordinary words
                exact[joined] = None
        for text in _pem_texts(value):
            exact.update(dict.fromkeys(ln for ln in (raw.strip() for raw in text.splitlines())
                                       if _SECRET_LINE.fullmatch(ln)))
    return tuple(sorted(exact, key=len, reverse=True))


def publish_secret_source_values(hermes_home: str | Path, values: dict[str, str], *,
                                 origin: str = SECRET_SOURCES_ORIGIN, min_chars: int = _MIN_VALUE_CHARS) -> None:
    """Replace ``hermes_home``'s values from ``origin`` with the ones it just applied."""
    from hermes_constants import hermes_home_key

    applied = {name: value for name, value in values.items() if isinstance(value, str)}
    exact = _exact_forms(applied, max(MIN_KNOWN_SECRET_CHARS, min_chars)) if applied else ()
    key = (hermes_home_key(hermes_home), origin)
    with _LOCK:
        if exact:
            _VALUES_BY_HOME[key] = exact
        else:
            _VALUES_BY_HOME.pop(key, None)


def secret_source_values(home: str) -> list[str]:
    """Every exact value registered for the home key ``home``, from every origin, longest first."""
    if not _VALUES_BY_HOME:
        return []
    with _LOCK:
        values = [v for key, forms in _VALUES_BY_HOME.items() if key[0] == home for v in forms]
    return sorted(values, key=len, reverse=True)


def redact_secret_source_values(text: str) -> str:
    """Exact-substring scrub of the current profile's applied secret-source values."""
    if not _VALUES_BY_HOME or not isinstance(text, str) or not text:
        return text
    from hermes_constants import hermes_home_key

    values = secret_source_values(hermes_home_key())
    if not values:
        return text
    return str(Redactor(_EXACT_ONLY, ((v, REDACTED_SECRET_SOURCE_VALUE) for v in values)).redact(text))
