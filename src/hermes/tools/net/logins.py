"""The sign-ins a tool reads from `auth.json`, as the model layer's store lends them: a named profile
(`<root>/profiles/<name>`) that has no login of a provider uses the root's, and a pool it owns no row of is
the root's (`main`'s profile-then-root fallback; a profile made with `share_auth` has no `auth.json` of its
own). Read only, offline, and light: no model layer import on the surface build's path.
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path


def _document(path: Path) -> Mapping[str, object]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _documents(home: str | os.PathLike[str]) -> tuple[Mapping[str, object], ...]:
    """The profile's store, then (for a named profile) the root's."""
    from hermes.core.home import Home

    own = Path(home) / "auth.json"
    try:
        found = Home.at(os.path.abspath(home))
    except (OSError, ValueError):
        return (_document(own),)
    if found.profile.is_default:
        return (_document(own),)
    return _document(own), _document(Path(found.root) / "auth.json")


def _section(document: Mapping[str, object], key: str, provider: str) -> object:
    section = document.get(key)
    return section.get(provider) if isinstance(section, Mapping) else None


def login(home: str | os.PathLike[str], provider: str) -> Mapping[str, object] | None:
    """`providers.<provider>` from the first store that has it."""
    for document in _documents(home):
        state = _section(document, "providers", provider)
        if isinstance(state, Mapping):
            return state
    return None


def pool(home: str | os.PathLike[str], provider: str) -> tuple[Mapping[str, object], ...]:
    """`credential_pool.<provider>` rows from the first store that holds any."""
    for document in _documents(home):
        rows = _section(document, "credential_pool", provider)
        if isinstance(rows, Sequence) and not isinstance(rows, str):
            found = tuple(r for r in rows if isinstance(r, Mapping))
            if found:
                return found
    return ()


def access_token(state: object) -> str:
    """The access token of a login or a pool row (`tokens.access_token`, else `access_token`), or ""."""
    if not isinstance(state, Mapping):
        return ""
    tokens = state.get("tokens")
    holder = tokens if isinstance(tokens, Mapping) else state
    return str(holder.get("access_token") or "").strip()
