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


def test_a_member_main_serves_answers_a_turn_and_its_approval_through_this_home(tmp_path: Path) -> None:
    """This tree's real gateway as the group's home and `main`'s as the member's: the home admits the turn at
    `main`'s `/v1/runs` under the grant `main` minted, shows the approval `main`'s run waits on, answers it there
    once, and publishes `main`'s reply as the member's message (main tui_gateway/hosted_room_peer_transport.py)."""
    from tests.e2e import fake_provider
    from tests.e2e.test_bot_relay_gateway import _rpc
    from tests.e2e.test_room_member_grants_gateway import RM, _until

    model = fake_provider.serve([RM, {"text": "Scout: nothing to remove, all clear."}], tmp_path / "requests.jsonl")
    procs = []
    try:
        member_port, home_port = _free_port(), _free_port()
        member_root, home_root = tmp_path / "member", tmp_path / "home-side"
        _seed(member_root / "home", model.server_address[1], member_port)
        with (member_root / "home" / "config.yaml").open("a") as config:
            config.write("approvals:\n  mode: manual\n  timeout: 120\n"
                         f"gateway:\n  room_link_url: http://127.0.0.1:{member_port}\n")
        procs.append(start("main", member_root / "home", member_root, member_port))
        home = home_root / "home"
        _seed(home, 9, home_port)
        with (home / "config.yaml").open("a") as config:
            config.write("approvals:\n  mode: manual\n")
        (home / "install_id").write_text(HOME_INSTALL + "\n")   # main's identity file, as a group's first write makes
        procs.append(start("rewrite", home, home_root, home_port))
        authority = AUTHORITY

        url = f"http://127.0.0.1:{member_port}"
        invitation = _mint(url, _seat(home_install_id=authority, authority_gateway_id=authority), tmp_path)
        catalog = invitation["catalog"]
        scout = {"profile": "default", "handle": "scout", "display_name": "Scout",
                 "peer": {"member_id": "scout", "installation_id": catalog["installation_id"],
                          "capability_digest": catalog["catalog_digest"]}}
        group = _rpc(home, "groups.create", room_id=ROOM, name="Across computers",
                     members=[{"profile": "default", "handle": "hermes", "display_name": "Hermes"}, scout])["result"]
        registered = _rpc(home, "groups.peer.register", room_id=ROOM, member_id="scout",
                          target_profile=invitation["target_profile"], grant=invitation["grant"],
                          target_url=catalog["endpoint"]["url"],
                          catalog=grants.canonical(catalog).decode("ascii"))["result"]
        assert registered["registered"] is True
        _rpc(home, "groups.send", room_id=ROOM, epoch=group["epoch"], revision=group["revision"], request="ask-scout",
             text="@scout please tidy the temp folder")

        def log() -> dict[str, Any]:
            return _rpc(home, "groups.log", room_id=ROOM)["result"]

        activity = _until(lambda: (lambda a: a if (a.get("answering") or {}).get("approvals") else None)(
            log()["activity"] or {}), timeout=120)
        (asked,) = activity["answering"]["approvals"]
        assert "rm -rf /tmp/hermes-room-peer-nothing-here" in asked["detail"]
        assert _rpc(home, "groups.approve", room_id=ROOM, task=activity["task"], attempt=1, prompt=asked["prompt"],
                    decision="once")["result"] == {"ok": True}
        done = _until(lambda: (lambda page: page if not page["pending"] else None)(log()), timeout=120)
        assert [(e["kind"], e["text"]) for e in done["events"]] == [
            ("message.user", "@scout please tidy the temp folder"),
            ("message.member", "Scout: nothing to remove, all clear."), ("turn.settled", "")]
        # main ran it in its hidden room conversation, once: the model saw the group's prompt in one run.
        asked_model = [r for r in fake_provider.requests(tmp_path / "requests.jsonl") if r["body"].get("tools")]
        assert len(asked_model) == 2
        assert "please tidy the temp folder" in json.dumps(asked_model[0]["body"]["messages"])
    finally:
        for proc in procs:
            stop(proc)
        model.shutdown()
        model.server_close()
