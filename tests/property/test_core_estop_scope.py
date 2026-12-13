"""The emergency stop as files (`hermes.core.estop`) and the scope values an activity binds (`hermes.core.scope`).

Estop: for any sequence of engage and lift from a profile home or the root, and any bytes left in a sentinel by
another program, a reader of the profile is paused exactly while a sentinel is there in its home or the root
(`main` ad08a5813c: a profile's gateway honours an operator's root pause), says why when the file says so, and a
dispatcher's gate logs once per engagement. Scope: a local scope fills in its owner and may administer; a hosted one
must name both; every malformed value is refused at construction, so nothing downstream checks again.
"""

import datetime
import logging
import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.core.estop import NAME, Estop, Gate, Paused, paused_reply
from hermes.core.home import Home, ProfileId
from hermes.core.scope import LOCAL_OWNER, LOCAL_TENANT, Fence, Group, Principal, Scope, System, TurnScope

ACTIONS = st.lists(st.tuples(st.sampled_from(["engage", "lift", "junk"]), st.sampled_from(["home", "root"]),
                             st.one_of(st.none(), st.text(max_size=8))), max_size=8)


@given(ACTIONS)
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_a_profile_is_paused_exactly_while_its_home_or_the_root_holds_a_sentinel(tmp_path: Path, actions) -> None:
    with tempfile.TemporaryDirectory(dir=tmp_path) as scratch:
        root = Path(scratch)
        home = Home.of(root, ProfileId.parse("work"))
        profile, top = Estop.of(home), Estop.of(Home.of(root, ProfileId.DEFAULT))
        reasons: dict[str, str | None] = {}
        for action, where, reason in actions:
            at = profile if where == "home" else top
            if action == "engage":
                at.engage(reason, datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC))
                reasons[where] = reason or None
            elif action == "junk":
                at.sentinel.parent.mkdir(parents=True, exist_ok=True)
                at.sentinel.write_bytes(b"\xff not json" if reason is None else b"[1, 2]")
                reasons[where] = None
            else:
                lifted = at.lift()
                # lifting from the profile removes every sentinel it sees (the root's too)
                gone = ["home", "root"] if where == "home" else ["root"]
                assert lifted == any(w in reasons for w in gone)
                for w in gone:
                    reasons.pop(w, None)
            state = profile.state()
            assert profile.paused() == bool(reasons) == (state is not None)
            if state is not None:
                first = "home" if "home" in reasons else "root"
                assert state.reason == reasons[first]
            assert top.paused() == ("root" in reasons)


def test_the_reply_and_the_gate_say_it_once_per_engagement(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    estop = Estop(tmp_path, tmp_path)
    assert paused_reply(estop) is None
    gate = Gate(estop, "cron", logging.getLogger("test.estop"))
    caplog.set_level(logging.INFO, "test.estop")
    assert not gate.held()
    estop.engage("maintenance")
    assert paused_reply(estop) == ("⏸️ Hermes is paused (maintenance). New work is on hold; run `hermes resume` to "
                                   "pick things back up.")
    assert gate.held() and gate.held()
    estop.lift()
    assert not gate.held()
    (tmp_path / NAME).write_text("")   # `touch ESTOP` pauses too, without a reason
    assert gate.held()
    assert paused_reply(estop) == "⏸️ Hermes is paused. New work is on hold; run `hermes resume` to pick things back up."
    told = [r.getMessage() for r in caplog.records]
    assert len(told) == 2 and "(reason: maintenance)" in told[0] and "reason" not in told[1]


def test_a_sentinel_that_cannot_be_checked_pauses_and_a_failed_write_still_leaves_one(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads and writes through any mode")
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / NAME).write_text('{"reason": "r", "engaged_at": "t"}')
    os.chmod(locked, 0)
    try:
        assert Estop(locked, locked).state() == Paused(None, None)
    finally:
        os.chmod(locked, 0o700)
    read_only = tmp_path / "ro"
    read_only.mkdir()
    os.chmod(read_only, 0o500)
    try:
        assert Estop(read_only, read_only).engage("x") == read_only / NAME
        assert not Estop(read_only, read_only).paused()   # nothing could be made there at all
    finally:
        os.chmod(read_only, 0o700)
    assert Estop(tmp_path / "a" / "b", tmp_path).engage(None).exists()   # the home is made when missing
    paused = Estop(tmp_path / "a" / "b", tmp_path).state()
    assert paused is not None and paused.reason is None and paused.engaged_at


def test_a_local_scope_fills_in_its_owner_and_a_hosted_one_must_name_it() -> None:
    person = Principal("ana")
    local = Scope(LOCAL_TENANT, "/home/h", person)
    assert (local.owner, local.can_administer, local.home(), local.is_local) == (person, True, "/home/h", True)
    assert Scope(LOCAL_TENANT, "/h", System("boot")).owner == LOCAL_OWNER
    with pytest.raises(ValueError, match="hosted"):
        Scope("acme", "agent-1", person)
    hosted = Scope("acme", "agent-1", person, owner=Group("team"), can_administer=False)
    assert hosted.home() is None and not hosted.is_local
    turn = hosted.for_turn("s1", "t1", Fence(3, 4))
    assert isinstance(turn, TurnScope) and (turn.owner, turn.can_administer) == (Group("team"), False)
    again = turn.for_turn("s2", "t2", Fence(5, 6))
    assert (again.session, again.turn, again.fence, again.owner) == ("s2", "t2", Fence(5, 6), Group("team"))


@pytest.mark.parametrize("make", [
    lambda: Principal(""), lambda: System(""), lambda: Group(""), lambda: Fence(0, 1), lambda: Fence(1, True),
    lambda: Scope("", "a", Principal("p")), lambda: Scope("local", "", Principal("p")),
    lambda: Scope("local", "a", "p"), lambda: Scope("local", "a", Principal("p"), owner="o"),
    lambda: Scope("local", "a", Principal("p"), can_administer=1),
    lambda: TurnScope("local", "a", Principal("p"), "", "t", Fence(1, 1)),
    lambda: TurnScope("local", "a", Principal("p"), "s", "", Fence(1, 1)),
    lambda: TurnScope("local", "a", Principal("p"), "s", "t", (1, 1)),
])
def test_a_malformed_value_is_refused_where_it_is_made(make) -> None:
    with pytest.raises((ValueError, TypeError)):
        make()
