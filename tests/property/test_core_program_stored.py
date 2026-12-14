"""A code-mode program as its tool row stores it (plans/codemode.md D10): any program reads back as it was written
(arguments past the stored bound cut, still JSON); a row this build did not write reads as no program and never
raises; and the program stays with the row when a compaction shortens its text."""

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.agent.conversation import codec
from hermes.agent.conversation.parts import Ending, Stub, StubKind
from hermes.core.ids import session_id, tool_call_id
from hermes.core.program import (
    STORED_ARGUMENT_CHARS,
    Program,
    ProgramCall,
    ProgramCallFailed,
    ProgramCallInterrupted,
    ProgramCallRefused,
    ProgramCallRunning,
    ProgramCallSucceeded,
    ProgramFailed,
    ProgramInterrupted,
    ProgramRunning,
    ProgramSucceeded,
    from_stored,
    stored_form,
)
from hermes.core.units import epoch_seconds
from hermes.tools import Status

took = st.floats(min_value=0, max_value=1e6, allow_nan=False)
text = st.text(max_size=40)
call_state = st.one_of(
    st.builds(ProgramCallRunning, since=st.floats(0, 4e9).map(epoch_seconds)),
    st.builds(ProgramCallSucceeded, duration_s=took),
    st.builds(ProgramCallFailed, status=st.sampled_from(["error", "denied", "invalid", "unknown_tool"]),
              message=text, duration_s=took),
    st.builds(ProgramCallRefused, reason=st.sampled_from(["budget", "stopped"])),
    st.builds(ProgramCallInterrupted, duration_s=took))
program_state = st.one_of(st.just(ProgramRunning()), st.builds(ProgramSucceeded, duration_s=took),
                          st.builds(ProgramFailed, error=text, duration_s=took),
                          st.builds(ProgramInterrupted, duration_s=took))
leaf = st.one_of(st.integers(), st.booleans(), st.none(), st.text(max_size=20),
                st.integers(0, 3 * STORED_ARGUMENT_CHARS).map("é".__mul__))
arguments = st.dictionaries(st.text(min_size=1, max_size=8),
                            st.recursive(leaf, lambda inner: st.one_of(
                                st.lists(inner, max_size=3), st.dictionaries(st.text(max_size=4), inner, max_size=3)),
                                max_leaves=6), max_size=4)


@st.composite
def programs(draw: st.DrawFn) -> Program:
    calls = tuple(ProgramCall(index=i, tool=draw(st.sampled_from(["read_file", "terminal", "write_file"])),
                              arguments=json.dumps(draw(arguments), ensure_ascii=False), state=draw(call_state))
                  for i in range(draw(st.integers(0, 6))))
    return Program(call=tool_call_id("call_1"), session=session_id("s-1"),
                   started_at=epoch_seconds(draw(st.floats(0, 4e9))), calls=calls, state=draw(program_state))


def _bounded(value: object) -> object:
    """What a stored argument must read as: the same shape, each text past the bound cut and marked."""
    if isinstance(value, str):
        return value[:STORED_ARGUMENT_CHARS] + "…" if len(value) > STORED_ARGUMENT_CHARS else value
    if isinstance(value, list):
        return [_bounded(v) for v in value]
    if isinstance(value, dict):
        return {k: _bounded(v) for k, v in value.items()}
    return value


@settings(max_examples=200, deadline=None)
@given(programs())
def test_a_stored_program_reads_back_as_written(program: Program) -> None:
    read = from_stored(json.loads(json.dumps(stored_form(program))))   # through the text column
    assert read is not None
    assert (read.call, read.session, read.started_at, read.state) == \
           (program.call, program.session, program.started_at, program.state)
    assert [(c.index, c.tool, c.state) for c in read.calls] == [(c.index, c.tool, c.state) for c in program.calls]
    for kept, given_ in zip(read.calls, program.calls, strict=True):
        assert json.loads(kept.arguments) == _bounded(json.loads(given_.arguments))


junk = st.recursive(st.one_of(st.none(), st.booleans(), st.integers(), st.floats(), st.text(max_size=8)),
                    lambda inner: st.one_of(st.lists(inner, max_size=4),
                                            st.dictionaries(st.text(max_size=8), inner, max_size=4)), max_leaves=20)


@settings(max_examples=300, deadline=None)
@given(programs(), st.data())
def test_a_row_this_build_did_not_write_reads_as_no_program(program: Program, data: st.DataObject) -> None:
    form = json.loads(json.dumps(stored_form(program)))
    key = data.draw(st.sampled_from(sorted(form)))
    form[key] = data.draw(junk)
    assert isinstance(from_stored(form), Program | None)   # never raises
    assert from_stored(data.draw(junk)) is None


@settings(max_examples=50, deadline=None)
@given(programs())
def test_the_program_stays_with_its_row_when_a_compaction_shortens_it(program: Program) -> None:
    output = '{"status": "success", "output": "lines: [1, 2, 3]"}'
    ended = Ending(Status.OK, None, 1.5)
    stored_row = codec.tool_parts(ended, None, output, (), program)
    assert codec.program_of("execute_code", output, stored_row) is not None
    assert codec.program_of("terminal", output, stored_row) is None   # only an execute_code row keeps one
    stub = Stub(StubKind.STUB, "[execute_code result shortened]")
    shortened = codec.tool_parts(ended, stub, stub.content, (), program)
    kept = codec.program_of("execute_code", stub.content, shortened)
    assert codec.decode_tool(shortened, stub.content).stub is not None and kept is not None
    assert [c.state for c in kept.calls] == [c.state for c in program.calls]
    assert codec.program_of("execute_code", output + " edited", stored_row) is None   # text changed since
