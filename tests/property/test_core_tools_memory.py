"""TS04 (shared state files): a memory write keeps every entry it did not touch, including ones
another conversation or the user added by hand since its own last look, and an unreadable store
file is refused, never read as empty and saved over.

Two conversations share one home; an operator edits `MEMORY.md` by hand, corrupts it and repairs
it. The model is the list of entries; after every step the file parses to exactly that list, or,
while it is corrupt, still holds the corrupt bytes.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.memory.handler import memory
from hermes.tools.registry.types import ConversationState, ToolContext

_DELIMITER = "\n§\n"
texts = st.text(alphabet="abcdefgh", min_size=1, max_size=8)
steps = st.lists(st.one_of(
    st.tuples(st.just("add"), st.integers(0, 1), texts),
    st.tuples(st.just("remove"), st.integers(0, 1), st.integers(0, 50)),
    st.tuples(st.just("hand_add"), texts),
    st.tuples(st.just("corrupt")),
    st.tuples(st.just("repair")),
), max_size=25)


def _ctx(home: Path) -> ToolContext:
    environ = {"HOME": str(home)}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState())


def _write(ctx: ToolContext, op: dict[str, Any]) -> dict[str, Any]:
    return json.loads(memory({"target": "memory", "operations": [op]}, ctx))


def _check(script: list[tuple[Any, ...]], home: Path) -> None:
    store = home / "memories" / "MEMORY.md"
    store.parent.mkdir(parents=True)
    writers = [_ctx(home), _ctx(home)]
    model: list[str] = []
    corrupt: bytes | None = None
    for step in script:
        match step:
            case ("add", w, text):
                answer = _write(writers[w], {"action": "add", "content": text})
                if corrupt is None and text not in model:
                    model.append(text)
            case ("remove", w, k) if model:
                answer = _write(writers[w], {"action": "remove", "old_text": model[k % len(model)]})
                if corrupt is None:
                    model.remove(model[k % len(model)])
            case ("hand_add", text) if corrupt is None:
                with open(store, "a", encoding="utf-8") as handle:
                    handle.write((_DELIMITER if store.exists() and store.stat().st_size else "") + text)
                if text not in model:
                    model.append(text)
            case ("corrupt",) if corrupt is None:
                corrupt = (store.read_bytes() if store.exists() else b"") + b"\xff"
                store.write_bytes(corrupt)
            case ("repair",) if corrupt is not None:
                store.write_text(_DELIMITER.join(model), encoding="utf-8")
                corrupt = None
            case _:
                continue
        if corrupt is not None:
            assert store.read_bytes() == corrupt, step
            if step[0] in ("add", "remove"):
                assert answer["success"] is False and "could not be read" in answer["error"], step
        else:
            on_disk = store.read_text(encoding="utf-8") if store.exists() else ""
            assert list(dict.fromkeys(e.strip() for e in on_disk.split(_DELIMITER) if e.strip())) == model, step


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(steps)
@example([("add", 0, "a"), ("corrupt",), ("add", 1, "b")])        # a failed read saved as empty wipes "a"
@example([("add", 0, "a"), ("hand_add", "b"), ("add", 1, "c")])   # a stale view drops the hand-added "b"
@example([("add", 0, "a"), ("add", 1, "b"), ("remove", 0, 0)])    # writer 0 never saw "b"
def test_writes_keep_foreign_entries_and_refuse_unreadable_files(
        tmp_path_factory: pytest.TempPathFactory, script: list[tuple[Any, ...]]) -> None:
    _check(script, tmp_path_factory.mktemp("memory") / "home")
