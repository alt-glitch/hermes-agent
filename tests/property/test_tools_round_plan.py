"""The round planner (`hermes.tools.registry.rounds.plan`) keeps the meaning of running a reply's calls one after
another (harness items 2 and 3; `main` 271a9d8ec6, cb1e059a98):

- every call appears once, in emission order;
- an exclusive call runs alone, so nothing crosses it;
- inside a parallel segment no writer's path overlaps another call's path;
- nothing is serialised without a reason: a parallel segment has at least two calls, two sequential segments are
  never adjacent, and a shared call starts a new run only when the run it follows ended for a conflict or a barrier.
"""

from hypothesis import given
from hypothesis import strategies as st

from hermes.tools.registry.rounds import EXCLUSIVE, Access, Claim, Shared, plan

PATHS = ["/w", "/w/a", "/w/a/x.txt", "/w/b", "/w/b/y.txt", "/v"]
claims = st.builds(Claim, st.sampled_from(PATHS), st.booleans())
accesses = st.one_of(st.just(EXCLUSIVE), st.builds(Shared, st.lists(claims, max_size=2).map(tuple)))


def _overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b.rstrip("/") + "/") or b.startswith(a.rstrip("/") + "/")


def _clash(left: Access, right: Access) -> bool:
    """The oracle: some path of one is, holds or sits in a path of the other, and one of the two writes it."""
    assert isinstance(left, Shared) and isinstance(right, Shared)
    return any((a.write or b.write) and _overlap(a.path, b.path) for a in left.claims for b in right.claims)


@given(st.lists(accesses, max_size=12))
def test_a_plan_is_the_sequential_run_with_safe_overlap(calls: list[Access]) -> None:
    segments = plan(calls)
    assert [i for s in segments for i in s.calls] == list(range(len(calls)))
    for before, after in zip(segments, segments[1:], strict=False):
        assert before.parallel or after.parallel, "two sequential segments side by side"
    for segment in segments:
        if not segment.parallel:
            continue
        assert len(segment.calls) >= 2
        members = [calls[i] for i in segment.calls]
        assert all(isinstance(m, Shared) for m in members)
        for n, left in enumerate(members):
            for right in members[n + 1:]:
                assert not _clash(left, right)
    # A shared call is held back from the run before it only by a conflict with that run (or the run's end at a
    # barrier): the first call of every parallel segment that follows another parallel segment clashes with it.
    for before, after in zip(segments, segments[1:], strict=False):
        if before.parallel and after.parallel:
            first = calls[after.calls[0]]
            assert any(_clash(calls[i], first) for i in before.calls)


def test_a_write_then_a_read_of_one_file_run_in_order() -> None:
    write, read = Shared((Claim("/w/n.txt", True),)), Shared((Claim("/w/n.txt", False),))
    assert [(s.parallel, s.calls) for s in plan([write, read])] == [(False, (0, 1))]


def test_reads_beside_a_command_stay_together() -> None:
    read = Shared((Claim("/w/a", False),))
    segments = plan([read, read, EXCLUSIVE, read, Shared((Claim("/w/b", True),))])
    assert [(s.parallel, s.calls) for s in segments] == [(True, (0, 1)), (False, (2,)), (True, (3, 4))]


def test_a_search_of_a_directory_waits_for_a_patch_inside_it() -> None:
    patch, search = Shared((Claim("/w/a/x.txt", True),)), Shared((Claim("/w/a", False),))
    assert [(s.parallel, s.calls) for s in plan([search, search, patch, search])] == [
        (True, (0, 1)), (False, (2, 3))]
