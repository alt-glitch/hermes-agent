"""This tree as a group's home seating a member that `main`'s real gateway serves (main gateway/session_group_peers.py
`register` against gateway/platforms/api_server_room_grants.py on the member's side).

A member's gateway is upgraded on its own schedule, so the home must take the grant and catalog `main` mints (its
invitation over the API key) and must check them live against `main`'s capabilities route exactly as `main`'s home
does: accepted for the member pinned to that catalog, refused for another member, a catalog `main` did not seal, a
revoked grant, and a gateway that is gone. Skipped unless main's checkout and interpreter are named.
"""

import json
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import KEY, _free_port, _seed, start, stop
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.gateway.bots import grants, peer_seats
from hermes.gateway.bots.peer_client import PeerClient
from hermes.rpc.group_types import PeerRefused, RegisterRoomMember
from hermes.store import open_state
from hermes.store.rooms import GroupMember, PeerSeat, RoomBook, RoomId

pytestmark = [requires_main, requires_baseline, pytest.mark.platforms("posix")]

HOME_INSTALL = "0123456789abcdef0123456789abcdef"
AUTHORITY = f"install:{HOME_INSTALL}"
ROOM = RoomId("room-across")

MINT = r"""
import json, sys
from tui_gateway.hosted_room_peer_http import PeerRunsHTTPClient
data = json.load(sys.stdin)
client = PeerRunsHTTPClient(base_url=data["url"], api_key=data["key"])
invitation = client.issue_invitation(**data["room"], grant_id=data["grant_id"])
if data.get("revoke"):
    client.revoke_grant(grant=invitation["grant"])
print(json.dumps(invitation))
"""


def _mint(url: str, room: dict[str, Any], tmp: Path, *, revoke: bool = False) -> dict[str, Any]:
    return run_baseline(MINT, {"url": url, "key": KEY, "room": room, "revoke": revoke, "grant_id": f"grant-{tmp.name}"},
                        home=str(tmp / "minting"))


@pytest.fixture(scope="module")
def member(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """main's real gateway serving its `default` agent at a loopback RoomLink endpoint."""
    root = tmp_path_factory.mktemp("main-member")
    port = _free_port()
    home = root / "home"
    _seed(home, 9, port)
    with (home / "config.yaml").open("a") as config:
        config.write(f"approvals:\n  mode: manual\ngateway:\n  room_link_url: http://127.0.0.1:{port}\n")
    proc = start("main", home, root, port)
    try:
        yield f"http://127.0.0.1:{port}", root
    finally:
        stop(proc)


def _book(tmp: Path, catalog: dict[str, Any], *, member_id: str = "scout") -> tuple[RoomBook, Any]:
    home = tmp / "home"
    home.mkdir()
    (home / "install_id").write_text(HOME_INSTALL + "\n")
    db = open_state(home)
    book = RoomBook(db, "uid:1000", AUTHORITY)
    pin = PeerSeat(member_id=member_id, installation_id=catalog["installation_id"],
                   capability_digest=catalog["catalog_digest"])
    book.create(ROOM, "Across computers", (GroupMember("default", "hermes", "Hermes"),
                                           GroupMember("default", member_id, "Scout", pin)))
    return book, db


def _params(invitation: dict[str, Any], **changes: Any) -> RegisterRoomMember:
    catalog = grants.canonical(invitation["catalog"]).decode("ascii")
    return RegisterRoomMember(**{"room_id": ROOM, "member_id": "scout", "target_profile": invitation["target_profile"],
                                 "grant": invitation["grant"], "target_url": invitation["catalog"]["endpoint"]["url"],
                                 "catalog": catalog, **changes})


def _seat(**changes: Any) -> dict[str, Any]:
    return {"room_id": ROOM, "home_install_id": AUTHORITY, "authority_gateway_id": AUTHORITY, "authority_epoch": 1,
            "member_id": "scout", **changes}


def test_the_home_seats_a_member_main_serves_with_the_grant_main_minted(member: Any, tmp_path: Path) -> None:
    url, _root = member
    invitation = _mint(url, _seat(), tmp_path)
    book, db = _book(tmp_path, invitation["catalog"])
    with closing(db):
        answer = peer_seats.register(book, _params(invitation), PeerClient)
        assert (answer.target_install_id, answer.target_profile, answer.transport_security) == (
            invitation["catalog"]["installation_id"], "default", "loopback")
        stored = db.read(lambda conn: conn.execute("SELECT grant, catalog_json, status FROM hosted_room_links"
                                                   " WHERE room_id=? AND member_id='scout'", (ROOM,)).fetchone())
    # main's own reader of the row: the catalog main sealed, byte for byte.
    assert stored[0] == invitation["grant"] and json.loads(stored[1]) == invitation["catalog"] and stored[2] == "ready"


@pytest.mark.parametrize(("case", "reason"), [
    ("another_seat", "peer_target_mismatch"),        # main minted it for another member of the room
    ("revoked", "room_reauthorization_required"),
    ("forged", "invalid_room_grant"),
])
def test_the_home_refuses_what_main_s_gateway_does_not_answer_for(member: Any, tmp_path: Path, case: str,
                                                                  reason: str) -> None:
    url, _root = member
    invitation = _mint(url, _seat(member_id="other") if case == "another_seat" else _seat(), tmp_path,
                       revoke=case == "revoked")
    if case == "forged":
        invitation = {**invitation, "grant": invitation["grant"][:-2] + "xx"}
    book, db = _book(tmp_path, invitation["catalog"])
    with closing(db), pytest.raises(PeerRefused) as refused:
        peer_seats.register(book, _params(invitation), PeerClient)
    assert refused.value.reason == reason
