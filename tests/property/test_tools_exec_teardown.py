"""TS13: process tree teardown. After `Child.kill` no descendant of a spawned command lives, including
`setsid`'d ones, SIGTERM-ignoring ones, reparented ones and children forked during the grace window;
a bystander in our own process group and this process are never signalled; a recorded identity whose
pid now names another process is never signalled.

Real processes on Linux: the trees are bash scripts. The check after a kill is this test's own scan of
/proc for the tag every member carries in its environment, independent of the scan `kill` uses.
Baseline counterexample (`main` e2e2a2fb43 / bbbcde8173): a SIGTERM-ignoring shell that forks during
the grace window left the late child alive; it is the first `@example`.
"""

import os
import signal
import subprocess
import time
from dataclasses import dataclass

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, consumes, invariant, precondition, rule

from hermes.core.proc import ProcessId, send_signal
from hermes.tools.exec import spawn as _spawn

pytestmark = pytest.mark.platforms("linux")


@dataclass(frozen=True)
class Node:
    setsid: bool
    on_term: str              # "die", "ignore", "fork" (ignore, and fork a new child on each TERM)
    children: tuple[Node, ...]


def _count(node: Node) -> int:
    return 1 + sum(_count(c) for c in node.children)


nodes = st.deferred(lambda: st.builds(
    Node, st.booleans(), st.sampled_from(["die", "ignore", "fork"]),
    st.lists(nodes, max_size=2).map(tuple)))
trees = nodes.filter(lambda n: _count(n) <= 4)


def _script(node: Node) -> str:
    trap = {"die": "", "ignore": "trap '' TERM; ", "fork": "trap 'sleep 300 &' TERM; "}[node.on_term]
    kids = "".join(("setsid " if c.setsid else "") + f"bash -c {_quote(_script(c))} & " for c in node.children)
    return f"{trap}{kids}while :; do sleep 300 & wait $!; done"


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _tagged(tag: str) -> set[int]:
    """Live processes carrying *tag*: the test's own scan, not the one under test."""
    needle, found = f"{_spawn.TAG_VAR}={tag}".encode(), set()
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as handle:
                if handle.read().rsplit(b")", 1)[1].split()[0] in (b"Z", b"X"):
                    continue
            with open(f"/proc/{name}/environ", "rb") as handle:
                if needle in handle.read().split(b"\0"):
                    found.add(int(name))
        except (OSError, IndexError):
            continue
    return found


def _spawn_tree(tree: Node) -> _spawn.Child:
    child = _spawn.spawn(["bash", "-c", _script(tree)], cwd="/", env={"PATH": os.environ["PATH"]})
    until = time.monotonic() + 5
    while len(_tagged(child.tag)) < 2 * _count(tree) and time.monotonic() < until:  # each node: bash + sleep
        time.sleep(0.02)
    return child


def _kill_and_check(child: _spawn.Child) -> None:
    assert child.kill(grace=0.2)
    assert _tagged(child.tag) == set()
    child.close()


SETTINGS = settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@SETTINGS
@given(trees)
@example(Node(False, "fork", (Node(False, "die", ()),)))
@example(Node(False, "ignore", (Node(True, "ignore", (Node(True, "fork", ()),)),)))
def test_kill_leaves_no_descendant(tree: Node) -> None:
    _kill_and_check(_spawn_tree(tree))


class Trees(RuleBasedStateMachine):
    """Several trees alive at once, killed in any order; a bystander in our own process group and
    this process outlive every kill."""

    handles = Bundle("handles")

    def __init__(self) -> None:
        super().__init__()
        self.bystander = subprocess.Popen(["sleep", "300"])      # our process group, untagged
        self.live: list[_spawn.Child] = []

    @precondition(lambda self: len(self.live) < 2)
    @rule(target=handles, tree=trees)
    def spawn(self, tree: Node) -> _spawn.Child:
        child = _spawn_tree(tree)
        self.live.append(child)
        return child

    @rule(child=consumes(handles))
    def kill(self, child: _spawn.Child) -> None:
        others = {pid for other in self.live if other is not child for pid in _tagged(other.tag)}
        _kill_and_check(child)
        self.live.remove(child)
        assert others <= {pid for other in self.live for pid in _tagged(other.tag)}   # siblings untouched

    @rule()
    def stale_identity_is_never_signalled(self) -> None:
        live = ProcessId.read(self.bystander.pid)
        assert live is not None and live.start_ticks is not None
        assert not send_signal(ProcessId(live.pid, live.start_ticks + 10_000, live.boot_id, live.pidns),
                               signal.SIGKILL)

    @invariant()
    def bystander_and_self_alive(self) -> None:
        assert self.bystander.poll() is None
        assert os.getpgid(self.bystander.pid) == os.getpgrp()

    def teardown(self) -> None:
        for child in self.live:
            child.kill(grace=0)
            child.close()
        self.bystander.kill()
        self.bystander.wait()


TestTrees = Trees.TestCase
TestTrees.settings = settings(max_examples=8, stateful_step_count=5, deadline=None,
                              suppress_health_check=[HealthCheck.too_slow])


def test_a_stop_gives_a_term_ignoring_command_main_s_one_second_before_kill() -> None:
    """A command that ignores TERM is KILLed after `main`'s grace (terminal_backends/local.py
    `_finish_posix_group_kills(term_grace_s=1.0)`), not later: a person's Stop frees the turn within about a
    second (harness 23 measured 2.03-2.05 s here against main's 1.05 s)."""
    child = _spawn_tree(Node(False, "ignore", ()))
    started = time.monotonic()
    assert child.kill()
    took = time.monotonic() - started
    assert _tagged(child.tag) == set()
    child.close()
    assert 0.9 <= took < 2.0, took   # 2.0 s of grace (the old value) never passes
