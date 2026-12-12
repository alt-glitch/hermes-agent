"""A delegate_task call as the value surfaces draw (`hermes.agent.delegation.tree.Tree`, `plans/product.md` §6):
each change publishes the whole tree to the conversation's tool state; a child shows the tool it runs; every child
reaches exactly one end, read from its result entry, and stays there."""

from hermes.agent.delegation.tree import Tree, queued
from hermes.agent.events import ToolFinished, ToolStarted
from hermes.core.delegation import (
    ChildFailed,
    ChildInterrupted,
    ChildQueued,
    ChildRunning,
    ChildSucceeded,
    ChildTimedOut,
    Delegation,
)
from hermes.model.types import ToolCall
from hermes.tools.registry.types import ConversationState, Status


def _tree(state: ConversationState, n: int = 2) -> Tree:
    return Tree("deleg_0001", "chat-1", "sync", [queued(i, f"goal {i}", f"sa-{i}-x", f"child-{i}", "m")
                                                  for i in range(n)], state)


def test_each_change_publishes_the_whole_tree_and_a_child_shows_its_tool() -> None:
    seen: list[Delegation] = []
    state = ConversationState(observe_delegation=seen.append)
    tree = _tree(state)
    assert [c.state for c in seen[0].children] == [ChildQueued(), ChildQueued()]
    tree.started(0)
    on_event = tree.observe(0)
    on_event(ToolStarted(ToolCall("c1", "terminal", "{}")))
    running = seen[-1].children[0].state
    assert isinstance(running, ChildRunning) and running.activity == "terminal" and running.tools == 1
    on_event(ToolFinished(ToolCall("c1", "terminal", "{}"), Status.OK, "done"))
    after = seen[-1].children[0].state
    assert isinstance(after, ChildRunning) and after.activity is None and after.tools == 1
    assert state.delegations["deleg_0001"] == seen[-1] and not seen[-1].settled


def test_every_child_reaches_one_end_from_its_entry_and_stays_there() -> None:
    seen: list[Delegation] = []
    state = ConversationState(observe_delegation=seen.append)
    tree = _tree(state, 4)
    for index, status in enumerate(["completed", "failed", "interrupted", "timeout"]):
        tree.started(index)
        tree.finished(index, {"status": status, "summary": f"said {index}", "error": f"why {index}" if index else None,
                              "duration_seconds": 1.5})
    ends = [c.state for c in seen[-1].children]
    assert [type(s) for s in ends] == [ChildSucceeded, ChildFailed, ChildInterrupted, ChildTimedOut]
    assert isinstance(ends[0], ChildSucceeded) and (ends[0].summary, ends[0].duration_s) == ("said 0", 1.5)
    assert isinstance(ends[1], ChildFailed) and ends[1].error == "why 1"
    assert seen[-1].settled
    published = len(seen)
    tree.finished(0, {"status": "failed", "error": "late"})  # a second end for the same child changes nothing
    tree.started(1)
    assert len(seen) == published and seen[-1].children[0].state == ends[0]


def test_a_tree_nobody_watches_still_keeps_its_newest_value() -> None:
    state = ConversationState()
    tree = _tree(state, 1)
    tree.started(0)
    assert isinstance(state.delegations["deleg_0001"].children[0].state, ChildRunning)


def test_the_displayed_goal_and_result_are_safe_to_keep_in_history() -> None:
    key = "sk-proj-" + "Q7f2" * 10
    child = queued(0, f"check {key}", "sa-0", "child", "m")
    state = ConversationState()
    tree = Tree("deleg_0001", "parent", "background", [child], state)
    tree.finished(0, {"status": "failed", "error": f"invalid key {key}"})
    assert key not in str(state.delegations)
    assert "invalid key" in str(state.delegations)
