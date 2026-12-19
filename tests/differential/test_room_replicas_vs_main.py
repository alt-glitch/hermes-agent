"""A group's replica and its fenced takeover against `main` (gateway/hosted_room_replicas.py over
persistence/sqlite/gateway/hosted_room_replicas.py): the same answers for the same sequence of pages, promotions and
demotions, and the same rows left behind.

Each seeded sequence replays one hosting gateway's log as pages a replica receives: in order, retried, late, with a
gap, from an older epoch (refused), from a newer authority (adopted), with a name or roster that changed (kept only
when newer, main 5802a9b454); then promotes the replica here (`authority.claimed` at the next epoch) and is shown a
newer authority (`authority.lost`), twice (idempotent). Skipped unless `HERMES_BASELINE` is set.
"""

import json
import random
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.store import open_state
from hermes.store.room_replicas import ReplicaEvent, ReplicaPage, ReplicaRefused
from hermes.store.rooms import RoomBook, RoomId

pytestmark = requires_baseline

INSTALL = "0123456789abcdef0123456789abcdef"
LOCAL = f"install:{INSTALL}"
ROOM = "room-r"

MAIN = r"""
import json, sys
from persistence_assembly import open_persistence, profile_scope
from gateway import hosted_room_replicas as replicas
data = json.load(sys.stdin)
REASONS = {"ReplicaGapError": "replica_gap", "ReplicaEpochRegressionError": "replica_epoch_regression",
           "RoomConflictError": "room_conflict"}
MESSAGES = {"replica not found": "replica_not_found", "this gateway already holds the room authority":
            "already_authority", "room is not locally authoritative; nothing to demote": "not_authority",
            "room not found in the local authoritative store": "room_not_found"}
out = []
with open_persistence(profile_scope()) as store:
    for op in data["ops"]:
        try:
            if op["op"] == "ingest":
                out.append(["ok", replicas.ingest_page(store, placement="profile", room_id=op["room"],
                                                       room_name=op["name"], members=op["members"],
                                                       page=op["page"], now=op["now"])])
            elif op["op"] == "promote":
                out.append(["ok", replicas.promote_replica(store, placement="profile", room_id=op["room"],
                                                           reason=op["reason"], now=op["now"])])
            elif op["op"] == "demote":
                out.append(["ok", replicas.demote_room(store, placement="profile", room_id=op["room"],
                                                       observed_gateway_id=op["gateway"],
                                                       observed_epoch=op["epoch"], now=op["now"])])
            else:
                out.append(["ok", replicas.replica_state(store, placement="profile", room_id=op["room"])])
        except Exception as error:
            name = type(error).__name__
            out.append(["refused", REASONS.get(name) or MESSAGES.get(str(error)) or name + ": " + str(error)])
print(json.dumps(out))
"""


def _log(rng: random.Random) -> list[dict[str, Any]]:
    """One hosting gateway's log: user and member messages, as main stores them."""
    events = []
    for seq in range(1, rng.randint(6, 14) + 1):
        member = rng.random() < 0.5
        actor = ({"kind": "member", "id": rng.choice(["dawn", "dusk"]), "display_name": "Dawn é"} if member
                 else {"kind": "user", "id": "uid:1000", "display_name": "You"})
        events.append({"seq": seq, "event_id": f"e-{seq}", "kind": "message.member" if member else "message.user",
                       "actor": actor, "authority_epoch": 1,
                       "payload": {"text": f"line {seq} ✓", "thread_id": "t-1"}, "created_at": 1_700_000_000.0 + seq})
    return events


def _ops(rng: random.Random) -> list[dict[str, Any]]:
    log = _log(rng)
    members = [{"member_id": "dawn", "profile": "dawn", "handle": "dawn", "target": {"kind": "local", "profile": "dawn"}},
               {"member_id": "dusk", "profile": "dusk", "handle": "dusk", "target": {"kind": "local", "profile": "dusk"}}]
    host, epoch, now, ops = "install:" + "b" * 32, 1, 1_700_001_000.0, []
    stored = 0
    for _ in range(rng.randint(6, 12)):
        now += 1
        case = rng.random()
        start = stored if case < 0.5 else rng.randint(0, min(len(log), stored + 2))   # in order, retried, gapped
        size = rng.randint(0, 4)
        page_epoch = epoch - 1 if case > 0.9 and epoch > 1 else epoch
        if 0.8 < case <= 0.9:
            host, epoch = "install:" + rng.choice("cd") * 32, epoch + 1      # the group moved to another host
            page_epoch = epoch
        events = log[start:start + size]
        name = rng.choice(["Garden", "Garden 2"])
        roster = members if rng.random() < 0.7 else members[:1]
        ops.append({"op": "ingest", "room": ROOM, "name": name, "members": roster, "now": now,
                    "page": {"events": events, "authority": {"gateway_id": host, "epoch": page_epoch},
                             "latest_seq": rng.choice([len(log), start + size, len(log) + 1])}})
        if events and start <= stored:
            stored = max(stored, events[-1]["seq"])
        if rng.random() < 0.3:
            ops.append({"op": "state", "room": ROOM})
    ops.append({"op": "demote", "room": ROOM, "gateway": host, "epoch": epoch + 1, "now": now + 1})   # not hosted
    ops.append({"op": "promote", "room": "room-missing", "reason": "authority-unreachable", "now": now + 2})
    ops.append({"op": "promote", "room": ROOM, "reason": "authority-unreachable", "now": now + 3})
    ops.append({"op": "promote", "room": ROOM, "reason": "authority-unreachable", "now": now + 4})   # no replica now
    ops.append({"op": "demote", "room": ROOM, "gateway": host, "epoch": epoch, "now": now + 5})      # older: refused
    ops.append({"op": "demote", "room": ROOM, "gateway": host, "epoch": epoch + 5, "now": now + 6})
    ops.append({"op": "demote", "room": ROOM, "gateway": host, "epoch": epoch + 5, "now": now + 7})  # idempotent
    ops.append({"op": "demote", "room": ROOM, "gateway": host, "epoch": epoch + 6, "now": now + 8})  # not ours now
    # A replica of a group this gateway already hosts cannot be promoted over it; nor one it is the authority of.
    first = {"events": log[:1], "authority": {"gateway_id": host, "epoch": epoch + 6}, "latest_seq": 1}
    ops.append({"op": "ingest", "room": ROOM, "name": "Garden", "members": members, "now": now + 9, "page": first})
    ops.append({"op": "promote", "room": ROOM, "reason": "authority-unreachable", "now": now + 10})
    mine = {"events": log[:2], "authority": {"gateway_id": LOCAL, "epoch": 3}, "latest_seq": 2}
    ops.append({"op": "ingest", "room": "room-mine", "name": "Mine", "members": members, "now": now + 11, "page": mine})
    ops.append({"op": "promote", "room": "room-mine", "reason": "authority-unreachable", "now": now + 12})
    return ops


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _ours(home: Path, ops: list[dict[str, Any]]) -> list[list[Any]]:
    out: list[list[Any]] = []
    with closing(open_state(home)) as db:
        book = RoomBook(db, "uid:1000", LOCAL)
        for op in ops:
            try:
                if op["op"] == "ingest":
                    page = op["page"]
                    done = book.replicate(ReplicaPage(
                        room_id=op["room"], name=op["name"], members_json=_canonical(op["members"]),
                        authority_gateway_id=page["authority"]["gateway_id"],
                        authority_epoch=page["authority"]["epoch"], latest_seq=page["latest_seq"],
                        events=tuple(ReplicaEvent(seq=e["seq"], event_id=e["event_id"], kind=e["kind"],
                                                  actor_json=_canonical(e["actor"]),
                                                  authority_epoch=e["authority_epoch"],
                                                  payload_json=_canonical(e["payload"]), created_at=e["created_at"])
                                     for e in page["events"])))
                    out.append(["ok", {"room_id": done.room_id, "stored_seq": done.stored_seq,
                                       "ingested": done.ingested, "caught_up": done.caught_up,
                                       "authority": {"gateway_id": done.authority_gateway_id,
                                                     "epoch": done.authority_epoch}}])
                elif op["op"] == "promote":
                    promoted = book.promote(RoomId(op["room"]), op["reason"])
                    out.append(["ok", {**asdict(promoted), "latest_seq": promoted.claim_seq}])
                elif op["op"] == "demote":
                    out.append(["ok", asdict(book.demote(RoomId(op["room"]), op["gateway"], op["epoch"]))])
                else:
                    state = book.replica(RoomId(op["room"]))
                    if state is None:
                        raise ReplicaRefused("replica_not_found", "replica not found")
                    row = asdict(state)
                    out.append(["ok", {**{k: v for k, v in row.items() if k not in (
                        "members_json", "authority_gateway_id", "authority_epoch")},
                        "members": json.loads(state.members_json),
                        "authority": {"gateway_id": state.authority_gateway_id, "epoch": state.authority_epoch}}])
            except ReplicaRefused as refused:
                out.append(["refused", refused.reason])
    return out


def _rows(home: Path) -> dict[str, Any]:
    with closing(sqlite3.connect(home / "state.db")) as db:
        def table(sql: str) -> list[tuple[Any, ...]]:
            try:
                return db.execute(sql).fetchall()
            except sqlite3.OperationalError:
                return []
        return {
            "replicas": table("SELECT room_id, name, members_json, authority_gateway_id, authority_epoch, last_seq,"
                              " latest_seq, event_bytes FROM hosted_room_replicas ORDER BY room_id"),
            "replica_events": table("SELECT * FROM hosted_room_replica_events ORDER BY room_id, seq"),
            "rooms": table("SELECT room_id, name, members_json, authority_gateway_id, authority_epoch, next_seq,"
                           " event_bytes, revision, disbanded_at FROM hosted_rooms ORDER BY room_id"),
            "events": table("SELECT room_id, seq, event_id, kind, actor_json, authority_epoch, payload_json"
                            " FROM hosted_room_events ORDER BY room_id, seq"),
        }


def _clockless(results: list[list[Any]]) -> list[list[Any]]:
    """The answers without wall-clock fields (each side reads its own clock for created_at/updated_at)."""
    return [[status, {k: v for k, v in body.items() if k not in ("created_at", "updated_at")}
             if isinstance(body, dict) else body] for status, body in results]


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5, 6, 7, 8])
def test_a_replica_and_its_takeover_match_main(tmp_path: Path, seed: int) -> None:
    ops = _ops(random.Random(seed))
    main_home, our_home = tmp_path / "main", tmp_path / "ours"
    for home in (main_home, our_home):
        home.mkdir()
        (home / "install_id").write_text(INSTALL + "\n")
    expected = run_baseline(MAIN, {"ops": ops}, home=str(main_home))
    actual = _ours(our_home, ops)
    assert _clockless(actual) == _clockless(expected)
    assert _rows(our_home) == _rows(main_home)
