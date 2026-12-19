"""The member side's RoomLink seat reservations and grant revocations against `main`'s (gateway/hosted_rooms.py over
persistence/sqlite/gateway/hosted_room_peers.py, the install's `shared-state.db`): the same answers for the same
sequence of reservations, revocations and checks, and each side reads the file the other wrote.

One seeded sequence per run mixes seats, authorities (newer and older epochs, another gateway at the same epoch),
lifetimes and clocks.
"""

import random
from dataclasses import asdict
from pathlib import Path
from typing import Any

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.store.room_grants import Outranked, RoomGrants, Scope

pytestmark = requires_baseline

MAIN = """
import json, os, sys
data = json.load(sys.stdin)
os.environ["HERMES_HOME"] = data["root"]
from gateway import hosted_rooms
from persistence_assembly import open_persistence, profile_scope

def attempt(run):
    try:
        return ["ok", run()]
    except Exception as error:
        return ["refused", type(error).__name__]

out = []
with open_persistence(profile_scope()) as store:
    for op, claims, expires, now in data["ops"]:
        if op == "reserve":
            out.append(attempt(lambda: hosted_rooms.reserve_peer_room(
                store, placement="shared", claims=claims, expires_at=expires, now=now)))
        elif op == "revoke":
            out.append(attempt(lambda: hosted_rooms.revoke_room_grant_scope(
                store, placement="shared", claims=claims, expires_at=expires, now=now)))
        elif op == "revoked":
            out.append(attempt(lambda: hosted_rooms.room_grant_is_revoked(
                store, placement="shared", claims=claims, now=now)))
        else:
            out.append(attempt(lambda: hosted_rooms.peer_room_grant_is_current(
                store, placement="shared", claims=claims, now=now)))
print(json.dumps(out))
"""

REFUSED = {"AuthorityConflictError": "Outranked", "HostedRoomError": "ValueError"}


def _ops(rng: random.Random) -> list[list[Any]]:
    ops: list[list[Any]] = []
    clock = 1_700_000_000.0
    for _ in range(160):
        clock += rng.choice([0.0, 1.0, 30.0, 400.0])
        scope = Scope(room_id=rng.choice(["room-1", "room-2"]), home_install_id="install:home",
                      authority_gateway_id=rng.choice(["install:home", "install:moved"]),
                      authority_epoch=rng.choice([1, 2, 3]), member_id=rng.choice(["m1", "m2"]),
                      target_install_id="install:member", target_profile=rng.choice(["default", "scribe"]),
                      issued_at=clock - rng.choice([0.0, 10.0, 900.0]))
        expires = clock + rng.choice([-5.0, 0.0, 300.0, 3600.0])
        op = rng.choice(["reserve", "reserve", "revoke", "revoked", "current", "current"])
        ops.append([op, asdict(scope), expires, clock])
        if op == "revoke":   # the grant it fences, and one issued after the fence
            ops.append(["revoked", asdict(scope), 0, clock])
            ops.append(["revoked", {**asdict(scope), "issued_at": clock + 1}, 0, clock + 1])
    # A seat whose newer authority's reservation was revoked still outranks an older authority's claim.
    seat = {"room_id": "room-9", "home_install_id": "install:home", "authority_gateway_id": "install:home",
            "member_id": "m1", "target_install_id": "install:member", "target_profile": "default"}
    clock += 10
    ops += [["reserve", {**seat, "authority_epoch": 3, "issued_at": clock}, clock + 3600, clock],
            ["revoke", {**seat, "authority_epoch": 3, "issued_at": clock}, clock + 3600, clock + 1],
            ["reserve", {**seat, "authority_epoch": 2, "issued_at": clock}, clock + 3600, clock + 2],
            ["current", {**seat, "authority_epoch": 2, "issued_at": clock}, 0, clock + 3]]
    return ops


def _ours(root: Path, ops: list[list[Any]]) -> list[list[Any]]:
    grants = RoomGrants(root)
    out: list[list[Any]] = []
    for op, claims, expires, now in ops:
        scope = Scope(**claims)
        try:
            if op == "reserve":
                out.append(["ok", grants.reserve(scope, expires, now)])
            elif op == "revoke":
                out.append(["ok", grants.revoke(scope, expires, now)])
            elif op == "revoked":
                out.append(["ok", grants.revoked(scope, now)])
            else:
                out.append(["ok", grants.current(scope, now)])
        except Outranked:
            out.append(["refused", "Outranked"])
        except ValueError:
            out.append(["refused", "ValueError"])
    return out


def test_seat_reservations_and_revocations_as_main(tmp_path: Path) -> None:
    ops = _ops(random.Random(20261214))
    main = [[r[0], REFUSED.get(r[1], r[1])] if r[0] == "refused" else r
            for r in run_baseline(MAIN, {"root": str(tmp_path / "theirs"), "ops": ops})]
    assert _ours(tmp_path / "ours", ops) == main
    kinds = {(op[0], tuple(r)) for op, r in zip(ops, main, strict=True)}
    assert ("current", ("ok", True)) in kinds and ("revoked", ("ok", True)) in kinds
    assert ("reserve", ("refused", "Outranked")) in kinds


def test_each_side_reads_the_seats_the_other_wrote(tmp_path: Path) -> None:
    """An upgraded install honours the seats main reserved, and a downgraded one the rewrite's."""
    ops = _ops(random.Random(7))
    writes = [op for op in ops if op[0] in ("reserve", "revoke")]
    reads = [[kind, claims, 0, now + 1] for _, claims, _, now in writes for kind in ("current", "revoked")]
    theirs, ours = tmp_path / "theirs", tmp_path / "ours"
    run_baseline(MAIN, {"root": str(theirs), "ops": writes})
    _ours(ours, writes)
    assert _ours(theirs, reads) == run_baseline(MAIN, {"root": str(ours), "ops": reads})


def test_main_takes_over_a_shared_file_only_the_rewrite_created(tmp_path: Path) -> None:
    """A downgrade after the rewrite created `shared-state.db` with only its two grant tables: main's writer sets up
    the rest of its schema on that file and keeps answering as it does on a file it created itself."""
    first, then = _ops(random.Random(3)), _ops(random.Random(4))
    later = [[op, claims, expires, now + 10_000] for op, claims, expires, now in then]
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    _ours(ours, [op for op in first if op[0] in ("reserve", "revoke")])
    run_baseline(MAIN, {"root": str(theirs), "ops": [op for op in first if op[0] in ("reserve", "revoke")]})
    assert run_baseline(MAIN, {"root": str(ours), "ops": later}) == run_baseline(
        MAIN, {"root": str(theirs), "ops": later})



SEAT = {"room_id": "room-7", "home_install_id": "install:home", "authority_gateway_id": "install:home",
        "authority_epoch": 1, "member_id": "m1", "target_install_id": "install:member", "target_profile": "default"}


def test_a_revoked_grant_stays_fenced_when_the_clock_stepped_back(tmp_path: Path) -> None:
    """A grant minted at T is revoked after the wall clock stepped back 0.7 s (this host's clock steps back that much
    about every 30 s under load), then the seat is invited again. The revoked grant stays fenced and the new one is
    live, on this side and as main reads the file. main's own writer fences only up to its clock, so after the step
    its revoked grant is live again once the seat is re-invited."""
    clock = 1_700_000_000.0
    ours = RoomGrants(tmp_path / "ours")
    old = Scope(**SEAT, issued_at=clock)
    ours.reserve(old, clock + 3600, clock)
    ours.revoke(old, clock + 3600, clock - 0.7)
    new = Scope(**SEAT, issued_at=ours.issue_time(Scope(**SEAT), clock - 0.5))
    ours.reserve(new, clock + 3600, clock - 0.5)
    reads = [[kind, asdict(grant), 0, clock - 0.4] for grant in (old, new) for kind in ("current", "revoked")]
    answers = [["ok", True], ["ok", True], ["ok", True], ["ok", False]]   # old: current, revoked; new: the same
    assert _ours(tmp_path / "ours", reads) == answers
    assert run_baseline(MAIN, {"root": str(tmp_path / "ours"), "ops": reads}) == answers

    stepped = {**SEAT, "issued_at": clock - 0.5}
    writes = [["reserve", asdict(old), clock + 3600, clock], ["revoke", asdict(old), clock + 3600, clock - 0.7],
              ["reserve", stepped, clock + 3600, clock - 0.5]]
    run_baseline(MAIN, {"root": str(tmp_path / "theirs"), "ops": writes})
    assert run_baseline(MAIN, {"root": str(tmp_path / "theirs"), "ops": reads[:2]}) == [["ok", True], ["ok", False]]
