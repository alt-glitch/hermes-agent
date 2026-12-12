"""A checkpoint-required child owns a separate provider, with no access to the parent's turn hooks."""

from pathlib import Path

import pytest
from tests.integration.test_agent_session import _reading, bodies, provider
from tests.integration.test_plugin_memory import CONFIG, install

from hermes.agent import Session
from hermes.agent.delegation.child import open_child

PLUGIN = """
from hermes_plugin.memory import MemoryProvider


def open_notes(plugin):
    class Notes(MemoryProvider):
        name = "notebook"
        pre_compress_checkpoint_api_version = 2

        def record(self, *parts):
            with (plugin.data_dir / "observed").open("a") as stream:
                print(self.key, *parts, file=stream)

        def initialize(self, session_id, **kwargs):
            self.key = session_id
            self.child = kwargs.get("agent_context") == "subagent"
            self.record("init", kwargs.get("platform"), kwargs.get("parent_session_id"))
            if self.child and FAILURE == "start":
                raise ValueError("private startup failure")

        def on_pre_compress(self, messages, *, require_checkpoint=False):
            self.record("checkpoint", require_checkpoint, "f0.txt" in str(messages))
            if FAILURE == "save":
                raise OSError("private save failure")
            return "Saved recent work"

        def prefetch(self, *args, **kwargs):
            self.record("prefetch")
            return "private recall"

        def system_prompt_block(self):
            return "parent prompt"

        def get_tool_schemas(self):
            return [{"name": "list_notes", "description": "List", "parameters": {"type": "object"}}]

        def unwanted(self, *args, **kwargs):
            self.record("other")

        sync_turn = on_turn_start = queue_prefetch = on_session_end = on_delegation = unwanted

        def shutdown(self):
            self.record("shutdown")
    return Notes()
"""


@pytest.mark.parametrize("condition", ["required", "optional", "start", "save"])
def test_only_required_child_compaction_gets_a_scoped_checkpoint(tmp_path: Path, condition: str) -> None:
    required = condition != "optional"
    config = CONFIG + f"compression:\n  checkpoint_required: {required}\n"
    steps = [{"text": "Ready."}, *_reading(tmp_path, 4)]
    with provider(tmp_path, steps, config, measured=True, aux_text="## Goal\nRead the files.") as (
        home, env, log,
    ):
        observed = install(home.path, PLUGIN + f"\nFAILURE = {condition!r}\n")
        with Session.open(home, environ=env, cwd=tmp_path / "work") as parent:
            assert parent.run_turn("Prepare to delegate.").text == "Ready."
            with open_child(parent._delegations.family, "sa-1-12345678", "Report your findings.") as child:
                for n in range(4):
                    assert child.run_turn(f"read f{n}.txt").text == f"reply {n}"
                before = list(child.transcript.messages)
                result = child.compact()
                if condition in ("start", "save"):
                    assert result.outcome == "aborted" and "checkpoint" in result.error.lower()
                    assert list(child.transcript.messages) == before
                else:
                    assert result.outcome == "compacted"
        rows = observed.read_text().splitlines()
        events = [line for line in rows if line.startswith(f"{child.id} ")]
        expected = [f"{child.id} init subagent {parent.id}"]
        if condition != "start":
            expected.append(f"{child.id} checkpoint True True")
        expected.append(f"{child.id} shutdown")
        assert events == (expected if required else [])
        assert rows[-1] == f"{parent.id} shutdown"
        calls = bodies(log)[1:]
        assert len([r for r in calls if not r.get("tools")]) == int(condition in ("required", "optional"))
        assert all(s not in str(calls) for s in ("private recall", "parent prompt", "list_notes"))


def test_checkpoint_child_never_reconfigures_or_closes_a_parent_singleton(tmp_path: Path) -> None:
    config = CONFIG + "compression:\n  checkpoint_required: true\n"
    steps = [{"text": "Parent."}, {"text": "Child."}, {"text": "Back."}]
    singleton = PLUGIN.replace("    return Notes()", """
    global instance
    if "instance" not in globals():
        instance = Notes()
    return instance""")
    with provider(tmp_path, steps, config) as (home, env, _):
        observed = install(home.path, singleton + '\nFAILURE = "none"\n')
        with Session.open(home, environ=env, cwd=tmp_path / "work") as parent:
            assert parent.run_turn("Prepare.").text == "Parent."
            with open_child(parent._delegations.family, "sa-1-12345678", "Find out.") as child:
                assert child.run_turn("Find out.").text == "Child."
            assert parent.run_turn("Report.").text == "Back."
        rows = observed.read_text().splitlines()
        assert all(row.startswith(f"{parent.id} ") for row in rows)
        assert rows.count(f"{parent.id} shutdown") == 1
