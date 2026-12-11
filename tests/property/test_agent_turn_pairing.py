"""AC1/AC8 (formal/turn_tool_pairing): every tool call gets exactly one result, its own, in the
run right after it; a synthetic result never stands in for a real one ("not run" only for a call
whose tool never started); at every turn exit the stored rows plus a new user row are a valid
request with no send-time repair; and whatever subset of rows reached the store, restoring them
gives a valid request too (the one repair, at load).

Drives the real `Transcript` (the only owner of pairing) through generated interleavings of
replies, tool starts, real results (also late and duplicate ones), stops and store failures.
"""

import contextlib

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from hermes.agent import IllegalAppend, Transcript, UserMessage
from hermes.model import AssistantTurn, Finish, ToolCall
from hermes.tools import Status, ToolOutcome


class StoreDown(Exception):
    pass


def valid_request(rows) -> list[str]:
    """Problems that make `rows` (without the system row) an invalid chat request prefix."""
    problems, open_ids = [], []
    for index, row in enumerate(rows):
        if row["role"] == "tool":
            if row["tool_call_id"] not in open_ids:
                problems.append(f"row {index}: result for {row['tool_call_id']} outside its call's run")
            else:
                open_ids.remove(row["tool_call_id"])
            continue
        if open_ids:
            problems.append(f"row {index}: {row['role']} row while {open_ids} are unanswered")
        open_ids = [call["id"] for call in row.get("tool_calls", ())]
    if open_ids:
        problems.append(f"end: {open_ids} unanswered")
    return problems


class Pairing(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.stored: list[dict] = []
        self.store_fails = False
        self.transcript = Transcript("system", self._sink)
        self.started: set[str] = set()
        self.next_id = 0

    def _sink(self, row, meta) -> None:
        if self.store_fails:
            raise StoreDown()
        self.stored.append(dict(row))

    @precondition(lambda self: not self.transcript.pending())
    @rule(text=st.text(max_size=5))
    def user_sends(self, text: str) -> None:
        with contextlib.suppress(StoreDown):
            self.transcript.append_user(UserMessage.typed(text))

    @precondition(lambda self: not self.transcript.pending())
    @rule(calls=st.integers(0, 3))
    def model_replies(self, calls: int) -> None:
        tool_calls = tuple(ToolCall(f"c{self.next_id + i}", "terminal", "{}") for i in range(calls))
        self.next_id += calls
        try:
            self.transcript.append_assistant(AssistantTurn("", tool_calls, Finish.TOOL_CALLS if calls else Finish.STOP))
        except StoreDown:
            self.stop("store failed")

    @precondition(lambda self: bool(self.transcript.pending()))
    @rule(data=st.data())
    def tool_starts(self, data) -> None:
        not_started = [c for c in self.transcript.pending() if c not in self.started]
        if not_started:
            call = data.draw(st.sampled_from(not_started))
            self.transcript.start(call)
            self.started.add(call)

    @rule(data=st.data())
    def tool_returns(self, data) -> None:
        """A real result, possibly late (after the turn closed it) or for a call never started."""
        if not self.started:
            return
        call = data.draw(st.sampled_from(sorted(self.started)))
        try:
            self.transcript.add_result(call, ToolOutcome(f"REAL {call}", Status.OK))
        except StoreDown:
            self.stop("store failed")

    @rule()
    def store_toggles(self) -> None:
        self.store_fails = not self.store_fails

    @rule(reason=st.sampled_from(["stop", "api error", "store failed"]))
    def stop(self, reason: str) -> None:
        with contextlib.suppress(StoreDown):
            self.transcript.close_open(reason)
        assert not self.transcript.pending()
        assert not valid_request([*self.transcript.messages, {"role": "user", "content": "next"}])

    @invariant()
    def one_result_per_call(self) -> None:
        rows = self.transcript.messages
        results = [row["tool_call_id"] for row in rows if row["role"] == "tool"]
        assert len(results) == len(set(results)), results
        for row in rows:
            if row["role"] == "tool" and row["content"].startswith("[Tool not run"):
                assert row["tool_call_id"] not in self.started, f"{row['tool_call_id']} ran but was told 'not run'"
            if row["role"] == "tool" and row["content"].startswith("[Tool outcome unknown"):
                assert row["tool_call_id"] in self.started

    @invariant()
    def stored_rows_restore_valid(self) -> None:
        restored = Transcript.restore("system", self.stored)
        assert not valid_request([*restored.messages, {"role": "user", "content": "next"}])

    @invariant()
    def prefix_valid_but_for_open_round(self) -> None:
        problems = valid_request(self.transcript.messages)
        assert all(p.startswith("end:") for p in problems), problems


Pairing.TestCase.settings = settings(max_examples=300, stateful_step_count=30, deadline=None)
TestPairing = Pairing.TestCase


def test_stop_during_concurrent_batch_marks_started_call_unknown() -> None:
    """The confirmed old counterexample (formal replay A): c1 started, c2 queued, stop. The old
    code told the model both were skipped; here c1 is "outcome unknown", c2 "not run", and c1's
    late real result replaces nothing."""
    transcript = Transcript("system")
    transcript.append_user(UserMessage.typed("look around"))
    transcript.append_assistant(AssistantTurn("", (ToolCall("c1", "image_generate", "{}"),
                                                   ToolCall("c2", "image_generate", "{}")), Finish.TOOL_CALLS))
    transcript.start("c1")
    assert [call.id for call, _ in transcript.close_open("interrupted")] == ["c1", "c2"]
    rows = {row["tool_call_id"]: row["content"] for row in transcript.messages if row["role"] == "tool"}
    assert rows["c1"].startswith("[Tool outcome unknown") and rows["c2"].startswith("[Tool not run")
    assert transcript.add_result("c1", ToolOutcome("REAL", Status.OK)) is False
    assert not valid_request([*transcript.messages, {"role": "user", "content": "next"}])


def test_failed_save_of_the_call_row_still_exits_valid() -> None:
    """Formal replay B: saving the tool-call row fails; the turn's exit still answers both calls."""
    stored: list[dict] = []
    failing = {"on": False}

    def sink(row, meta):
        if failing["on"]:
            raise StoreDown()
        stored.append(dict(row))

    transcript = Transcript("system", sink)
    transcript.append_user(UserMessage.typed("look around"))
    failing["on"] = True
    with contextlib.suppress(StoreDown):
        transcript.append_assistant(AssistantTurn("", (ToolCall("c1", "t", "{}"), ToolCall("c2", "t", "{}")),
                                                  Finish.TOOL_CALLS))
    failing["on"] = False
    transcript.close_open("store failed")
    assert not valid_request([*transcript.messages, {"role": "user", "content": "next"}])


def test_user_row_cannot_follow_open_calls() -> None:
    transcript = Transcript("system")
    transcript.append_user(UserMessage.typed("hi"))
    transcript.append_assistant(AssistantTurn("", (ToolCall("c1", "t", "{}"),), Finish.TOOL_CALLS))
    try:
        transcript.append_user(UserMessage.typed("again"))
    except IllegalAppend:
        return
    raise AssertionError("append_user accepted a row after an unanswered call")
