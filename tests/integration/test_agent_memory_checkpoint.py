"""A v2 provider must durably save the transcript before required compression may proceed."""

from typing import Any

import pytest

from hermes.agent import memory
from hermes.core.json import JsonObject

ROWS = [{"role": "user", "content": "Remember tea", "api_key": "invented-long-key-123456"}]


class Checkpoint(memory.MemoryProvider):
    name = "checkpoint"
    pre_compress_checkpoint_api_version = 2

    def __init__(self) -> None:
        self.calls: list[tuple[Any, bool]] = []

    def on_pre_compress(self, messages: Any, *, require_checkpoint: bool = False) -> str:
        self.calls.append((messages, require_checkpoint))
        return ""


def test_gate_is_explicit_even_when_the_checkpoint_has_no_summary_text() -> None:
    provider = Checkpoint()
    backend = memory.Memory(provider, "session")
    assert backend.pre_compress(ROWS, require_checkpoint=True) == ""
    assert backend.pre_compress(ROWS) == ""
    assert [required for _, required in provider.calls] == [True, False]
    for rows, _ in provider.calls:
        assert rows[0]["content"] == "Remember tea"
        assert "invented-long-key" not in str(rows)


def test_the_bare_v2_callback_receives_no_new_keyword() -> None:
    class Bare(memory.MemoryProvider):
        pre_compress_checkpoint_api_version = 2

        def on_pre_compress(self, messages: Any) -> str:
            return "saved"

    assert memory.Memory(Bare(), "s").pre_compress(ROWS, require_checkpoint=True) == "saved"


def test_optional_hook_is_best_effort_but_a_required_failure_is_terminal() -> None:
    class Failing(Checkpoint):
        def on_pre_compress(self, messages: Any, *, require_checkpoint: bool = False) -> str:
            raise OSError("sensitive plugin error")

    for provider in (memory.MemoryProvider(), Failing()):
        backend = memory.Memory(provider, "s")
        assert backend.pre_compress(ROWS) == ""
        with pytest.raises(memory.CheckpointUnavailable) as err:
            backend.pre_compress(ROWS, require_checkpoint=True)
        assert "sensitive" not in str(err.value)


def test_v2_saves_direct_evidence_and_leaves_display_data_local() -> None:
    provider = Checkpoint()
    rows: list[JsonObject] = [{"role": "user", "content": "summary from a prior turn"},
            {"role": "system", "content": "instructions"},
            {"role": "user", "content": "source", "display_metadata": {"withheld_prompt": "host only", "n": 1}},
            {"role": "assistant", "content": "   ", "tool_calls": [1]},
            {"role": "tool", "content": "tool output"},
            {"role": "assistant", "content": "prose", "tool_calls": [2]},
            {"role": "assistant", "content": "old summary", "_compressed_summary": True}]
    memory.Memory(provider, "s").pre_compress(rows, summaries={0}, require_checkpoint=True)
    assert provider.calls == [([{"role": "user", "content": "source", "display_metadata": {"n": 1}},
                                {"role": "assistant", "content": "prose"}], True)]
    assert rows[5]["tool_calls"] == [2]


def test_declaring_v2_without_implementing_a_checkpoint_cannot_drop_history() -> None:
    class Empty(memory.MemoryProvider):
        pre_compress_checkpoint_api_version = 2

    with pytest.raises(memory.CheckpointUnavailable):
        memory.Memory(Empty(), "s").pre_compress(ROWS, require_checkpoint=True)
