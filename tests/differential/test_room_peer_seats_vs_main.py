"""A group chat's member on another computer (a peer seat) in the room's stored roster, against `main`.

`main`'s home pins such a member when the group is made (apps/desktop canonical-groups.ts `rosterEntry`: member id =
its handle, target {kind "peer", peer_id, installation_id, profile, capability_digest}), and later binds a grant to
it only when the grant's catalog matches that pin (gateway/session_group_peers.register). So the roster is the
contract between the two installs' versions: a room this tree made must read in `main` with the same peer pin, and a
room `main` made must read here with it; and `main`'s rule that a peer is seated only at creation holds here too.
"""

from contextlib import closing
from pathlib import Path

import pytest
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.store import open_state
from hermes.store.rooms import GroupMember, PeerSeat, Refused, RoomBook, RoomId

pytestmark = requires_baseline

INSTALL = "0123456789abcdef0123456789abcdef"
AUTHORITY = f"install:{INSTALL}"
OWNER = "uid:1000"
ROOM = RoomId("room-peers")
LENT = PeerSeat(member_id="scout", installation_id="install:" + "b" * 32, capability_digest="c" * 64)
TEAM = (GroupMember("default", "hermes", "Hermes"), GroupMember("work", "work", "Work"),
        # The other computer lends its own `default`: the same profile name as a member served here.
        GroupMember("default", "scout", "Scout (laptop)", LENT))

READ = r"""
import json, sys
from persistence_assembly import open_persistence, profile_scope
args = json.load(sys.stdin)
with open_persistence(profile_scope()) as store:
    room = store.hosted_rooms.room_state(placement="profile", room_id=args["room"])
print(json.dumps({"members": room["members"], "authority": room["authority_gateway_id"]}))
"""

CREATE = r"""
import json, sys
from persistence_assembly import open_persistence, profile_scope
args = json.load(sys.stdin)
with open_persistence(profile_scope()) as store:
    store.hosted_rooms.create_room(placement="profile", room_id=args["room"], name="Made by main",
                                   members=args["members"], authority_gateway_id=args["authority"])
print(json.dumps(True))
"""

EDIT = r"""
import json, sys
from session_rules.hosted_rooms import check_member_edit
args = json.load(sys.stdin)
out = []
for proposed in args["proposed"]:
    try:
        check_member_edit(proposed, args["previous"], [], {"routing": "everyone", "lead_member_id": ""})
        out.append("ok")
    except Exception as error:
        out.append(type(error).__name__)
print(json.dumps(out))
"""


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    (home / "install_id").write_text(INSTALL + "\n")
    return home


def test_main_reads_the_peer_pin_this_tree_wrote(tmp_path: Path) -> None:
    home = _home(tmp_path)
    with closing(open_state(home)) as db:
        group = RoomBook(db, OWNER, AUTHORITY).create(ROOM, "Across computers", TEAM)
    assert group.local and [m.member_id for m in group.members] == ["default", "work", "scout"]
    room = run_baseline(READ, {"room": ROOM}, home=str(home))
    assert room["authority"] == AUTHORITY
    assert room["members"] == [
        {"member_id": "default", "profile": "default", "handle": "hermes", "display_name": "Hermes",
         "target": {"kind": "local", "profile": "default"}},
        {"member_id": "work", "profile": "work", "handle": "work", "display_name": "Work",
         "target": {"kind": "local", "profile": "work"}},
        # What main's register compares with the grant's catalog: kind, installation, digest, profile.
        {"member_id": "scout", "profile": "default", "handle": "scout", "display_name": "Scout (laptop)",
         "target": {"kind": "peer", "peer_id": LENT.installation_id, "installation_id": LENT.installation_id,
                    "profile": "default", "capability_digest": LENT.capability_digest}}]


def test_this_tree_reads_the_peer_pin_main_wrote(tmp_path: Path) -> None:
    home = _home(tmp_path)
    open_state(home).close()
    members = [
        {"member_id": "default", "profile": "default", "handle": "hermes", "target": {"kind": "local",
                                                                                      "profile": "default"}},
        {"member_id": "scout-laptop", "profile": "research", "handle": "scout-laptop", "display_name": "Scout",
         "target": {"kind": "peer", "peer_id": "install:" + "d" * 32, "installation_id": "install:" + "d" * 32,
                    "profile": "research", "capability_digest": "e" * 64}}]
    assert run_baseline(CREATE, {"room": ROOM, "members": members, "authority": AUTHORITY}, home=str(home))
    with closing(open_state(home)) as db:
        db.write(lambda conn: conn.execute("INSERT INTO state_meta (key, value) VALUES (?, ?)",
                                           ("gateway.hosted.owner.v1:" + ROOM, OWNER)))
        (group,) = RoomBook(db, OWNER, AUTHORITY).groups()
    assert group.local   # every seat is driven here: its own agent and the pinned peer
    assert group.members == (
        GroupMember("default", "hermes", ""),
        GroupMember("research", "scout-laptop", "Scout", PeerSeat(
            member_id="scout-laptop", installation_id="install:" + "d" * 32, capability_digest="e" * 64)))


def _seat(member: GroupMember) -> dict[str, object]:
    return {"member_id": member.member_id, "profile": member.profile, "handle": member.handle,
            "display_name": member.display_name, "target": member.target()}


@pytest.mark.parametrize("proposed", [
    # main: RoomMembershipPeerError "Adding a Bot from another gateway is only available when creating a room."
    (*TEAM[:2], TEAM[2]),
    (TEAM[0], GroupMember("default", "scout", "Scout", LENT)),
])
def test_a_peer_is_seated_only_when_the_group_is_made_as_in_main(tmp_path: Path,
                                                                 proposed: tuple[GroupMember, ...]) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, OWNER, AUTHORITY)
        group = book.create(ROOM, "Here only", TEAM[:2])
        with pytest.raises(Refused, match="only available when creating a group"):
            book.replace_members(group.version, "add-peer", proposed)
    verdict = run_baseline(EDIT, {"previous": [_seat(m) for m in TEAM[:2]],
                                  "proposed": [[_seat(m) for m in proposed]]})
    assert verdict == ["RoomMembershipPeerError"]


def test_two_computers_may_lend_the_same_profile_name_but_not_the_same_member_id(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, OWNER, AUTHORITY)
        book.create(ROOM, "Two defaults", TEAM)
        clash = GroupMember("other", "scout2", "", PeerSeat(member_id="DEFAULT", installation_id=LENT.installation_id,
                                                           capability_digest=LENT.capability_digest))
        with pytest.raises(Refused, match="distinct"):
            book.create(RoomId("room-clash"), "Clash", (*TEAM[:2], clash))
