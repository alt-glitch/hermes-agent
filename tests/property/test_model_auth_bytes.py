"""CFG-NOOP-SAVE (applied to `auth.json`): a read and write that changes nothing semantically leaves
the file as `main` would write it, and a change to one value moves no other byte.

`main` (`hermes_cli/auth.py` `_load_auth_store`, `_save_auth_store`, `utils/files.py`
`atomic_json_write`) keeps the keys in the order it read them, sets `version` and `updated_at` in
place (appended when absent), starts a new store as `{"version": 1, "providers": {}}` and writes
`json.dumps(indent=2, ensure_ascii=False)` with no final newline. The oracle below is that
algorithm, written from `main`'s code; the store under test must produce the same bytes for every
generated document, whatever unknown providers, fields and key orders it holds.

`@example`s: the services lead's finding (a new store got `version` after `providers` and a final
newline) and the order a file without `version` gets after a change (`version` last, as `main`).
"""
from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.model.credentials import AuthStore

NOW = 1_800_000_000.0
STAMP = datetime.fromtimestamp(NOW, UTC).isoformat()

names = st.text(st.characters(codec="utf-8", exclude_characters="\x00"), min_size=1, max_size=8)
scalars = st.none() | st.booleans() | st.integers(-10**6, 10**6) | st.text(max_size=12) | st.floats(
    allow_nan=False, allow_infinity=False, width=32)
values = st.recursive(scalars, lambda inner: st.lists(inner, max_size=3) | st.dictionaries(names, inner, max_size=3),
                      max_leaves=8)
rows = st.lists(st.fixed_dictionaries({"id": st.text("abcdef0123", min_size=1, max_size=6)},
                                      optional={"label": st.text(max_size=8), "access_token": st.text(max_size=8),
                                                "priority": st.integers(0, 5), "future_field": values}),
                max_size=3)
pools = st.dictionaries(st.sampled_from(["openrouter", "nous", "some-renamed-provider", "copilot"]), rows, max_size=3)
logins = st.dictionaries(st.sampled_from(["nous", "openai-codex", "an-unknown-provider"]),
                         st.dictionaries(names, values, max_size=4), max_size=3)


@st.composite
def documents(draw: st.DrawFn) -> dict[str, Any]:
    parts: dict[str, Any] = {"providers": draw(logins)}
    if draw(st.booleans()):
        parts["credential_pool"] = draw(pools)
    if draw(st.booleans()):
        parts["version"] = 1
    if draw(st.booleans()):
        parts["active_provider"] = draw(st.none() | st.sampled_from(["nous", "openrouter"]))
    if draw(st.booleans()):
        parts["updated_at"] = "2026-01-01T00:00:00+00:00"
    for key, value in draw(st.dictionaries(st.sampled_from(["suppressed_sources", "zz_future", "aa_future"]), values,
                                           max_size=2)).items():
        parts[key] = value
    order = draw(st.permutations(list(parts)))
    return {key: parts[key] for key in order}


def main_save(text: str | None, change: Callable[[dict[str, Any]], None]) -> str:
    """`main`'s load, change, save (the oracle)."""
    raw = json.loads(text) if text is not None else None
    sections = isinstance(raw, dict) and any(isinstance(raw.get(k), dict) for k in ("providers", "credential_pool"))
    if isinstance(raw, dict) and sections:
        raw.setdefault("providers", {})
    else:
        raw = {"version": 1, "providers": {}}
    change(raw)
    raw["version"] = 1
    raw["updated_at"] = STAMP
    return json.dumps(raw, indent=2, ensure_ascii=False)


def touch_first_row(document: dict[str, Any]) -> None:
    pool = document.get("credential_pool")
    for provider_rows in (pool.values() if isinstance(pool, dict) else ()):
        for row in provider_rows:
            row["last_status"] = "exhausted"
            return
    document["active_provider"] = "anthropic"  # never generated, so the change is always a change


def home_with(text: str | None) -> Path:
    home = Path(tempfile.mkdtemp(prefix="auth-bytes-"))
    if text is not None:
        (home / "auth.json").write_text(text, encoding="utf-8")
    return home


@settings(max_examples=150, deadline=None)
@given(documents())
@example({"credential_pool": {"openrouter": [{"id": "a"}]}, "providers": {}})
def test_a_change_writes_what_main_writes(document: dict[str, Any]) -> None:
    text = json.dumps(document, indent=2, ensure_ascii=False)
    home = home_with(text)
    AuthStore.at(home).transact(touch_first_row, now=NOW)
    assert (home / "auth.json").read_text(encoding="utf-8") == main_save(text, touch_first_row)


@settings(max_examples=100, deadline=None)
@given(documents())
def test_reading_or_changing_nothing_never_writes(document: dict[str, Any]) -> None:
    text = json.dumps(document, indent=2, ensure_ascii=False)
    home = home_with(text)
    store = AuthStore.at(home)
    store.read()
    store.transact(lambda doc: None, now=NOW)
    store.transact(lambda doc: doc.setdefault("providers", {}), now=NOW)
    assert (home / "auth.json").read_text(encoding="utf-8") == text


def test_a_new_store_starts_as_mains_empty_store() -> None:
    """The services lead's finding: `version` came after `providers`, and the file ended in a newline."""
    home = home_with(None)

    def sign_in(document: dict[str, Any]) -> None:
        document["providers"]["nous"] = {"access_token": "x"}
        document["active_provider"] = "nous"

    AuthStore.at(home).transact(sign_in, now=NOW)
    written = (home / "auth.json").read_text(encoding="utf-8")
    assert written == main_save(None, sign_in)
    assert written.startswith('{\n  "version": 1,\n  "providers"') and not written.endswith("\n")
