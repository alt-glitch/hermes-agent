"""RoomLink's member side on the real gateway (`hermes gateway run` with `API_SERVER_KEY`): a room hosted elsewhere is
invited to seat this install's agent, reads its catalog, renews and gives back the grant, with main's answers
(gateway/platforms/api_server_room_grants.py): codes, statuses and bodies. main itself then reads what this gateway
minted (the grant under the install's secret, the catalog's digest and policy, the seat in `shared-state.db`), so a
home gateway of either version and a downgrade of this install keep the seat.
"""

import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.differential.baseline import requires_baseline, run_baseline
from tests.e2e.test_bot_relay_gateway import _server_events, _server_stream

HERMES = str(Path(sys.executable).parent / "hermes")
KEY = "test-key-0123456789abcdef"
ROOM = {"room_id": "room-7", "home_install_id": "install:" + "a" * 32, "authority_gateway_id": "install:" + "a" * 32,
        "authority_epoch": 1, "member_id": "member-scribe"}
pytestmark = pytest.mark.platforms("posix")


class Client:
    def __init__(self, port: int, proc: subprocess.Popen[bytes] | None = None) -> None:
        self.port = port
        self.proc = proc

    def call(self, method: str, path: str, body: Any = None, *, key: bool = False,
             grant: str | None = None, raw: bytes | None = None) -> tuple[int, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {KEY}"
        if grant is not None:
            headers["Authorization"] = f"HermesRoom {grant}"
        payload = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, json.loads(data) if data.startswith(b"{") else data


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[Callable[..., tuple[Client, Path]]]:
    procs: list[subprocess.Popen[bytes]] = []

    def start(config: str, model: int = 9, *, again: tuple[Client, Path] | None = None) -> tuple[Client, Path]:
        """A gateway on a fresh home, or *again* on that gateway's home and port after it stopped."""
        if again is not None:
            port, home = again[0].port, again[1]
        else:
            home = tmp_path / f"home{len(procs)}"
            home.mkdir()
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake\n"
                                              f"  base_url: http://127.0.0.1:{model}/v1\n"
                                              + config.replace("{port}", str(port)))
            (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nAPI_SERVER_KEY={KEY}\nAPI_SERVER_PORT={port}\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "API_SERVER"))}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL))
        client = Client(port, procs[-1])
        deadline = time.monotonic() + 40
        while not _answers(client):
            assert time.monotonic() < deadline and procs[-1].poll() is None, "the API never answered"
            time.sleep(0.05)
        return client, home

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=30)


def _answers(client: Client) -> bool:
    try:
        return client.call("GET", "/health")[0] == 200
    except OSError:
        return False


def _error(message: str, kind: str, code: str | None) -> dict[str, Any]:
    return {"error": {"message": message, "type": kind, "param": None, "code": code}}


INVALID = _error("Room authorization is invalid or expired.", "gateway_auth_error", "invalid_room_grant")
RENEW = _error("Room authorization needs to be renewed.", "gateway_auth_error", "room_reauthorization_required")
LINK = "gateway:\n  room_link_url: https://member.example.test/hermes\n"


def test_a_room_seats_an_agent_reads_its_catalog_renews_and_gives_the_grant_back(gateway) -> None:
    client, home = gateway("approvals:\n  mode: smart\nagent:\n  max_turns: 40\n" + LINK)
    assert not (home / ".room-link-grant-secret").exists()
    # Reading capabilities before any grant exists never mints the secret (main cf4adea747).
    assert client.call("GET", "/v1/room-members/capabilities", grant="x.y") == (401, INVALID)
    assert not (home / ".room-link-grant-secret").exists()

    assert client.call("POST", "/v1/room-members/invitations", ROOM)[0] == 401   # the API key mints, nothing else
    status, invitation = client.call("POST", "/v1/room-members/invitations", {**ROOM, "ttl_seconds": 600}, key=True)
    assert status == 201 and invitation["object"] == "hermes.room_member.invitation"
    assert invitation["target_profile"] == "default"
    assert invitation["status_expires_at"] - invitation["expires_at"] == 0   # status horizon defaults to the ttl
    catalog = invitation["catalog"]
    assert catalog["endpoint"] == {"available": True, "url": "https://member.example.test/hermes",
                                   "transport_security": "tls"}
    assert catalog["execution_policy"]["approval_mode"] == "smart"
    assert catalog["execution_policy"]["max_iterations"] == 40 and catalog["link_modes"] == ["direct"]
    grant = invitation["grant"]

    status, read = client.call("GET", "/v1/room-members/capabilities", grant=grant)
    assert status == 200 and read == {"object": "hermes.room_member.capabilities", **ROOM,
                                      "target_profile": "default", "catalog": catalog}
    assert client.call("GET", "/v1/room-members/capabilities", grant=grant + "x") == (401, INVALID)

    status, renewed = client.call("POST", "/v1/room-members/grants/refresh", {"ttl_seconds": 120}, grant=grant)
    assert status == 200 and renewed["object"] == "hermes.room_member.grant"
    assert renewed["status_expires_at"] == invitation["status_expires_at"] and renewed["grant"] != grant
    assert renewed["execution_policy"] == catalog["execution_policy"]
    assert 0 < renewed["expires_at"] - time.time() <= 120
    assert client.call("POST", "/v1/room-members/grants/refresh", {"ttl_seconds": 1, "x": 1}, grant=grant) == (
        400, _error("Grant refresh accepts only ttl_seconds.", "invalid_request_error", "invalid_room_grant_refresh"))

    assert client.call("POST", "/v1/room-members/grants/revoke", {"why": "x"}, grant=grant) == (
        400, _error("Grant revoke accepts no fields.", "invalid_request_error", "invalid_room_grant_revoke"))
    revoked = (200, {"object": "hermes.room_member.grant.revocation", "revoked": True})
    assert client.call("POST", "/v1/room-members/grants/revoke", {}, grant=grant) == revoked
    # Every grant of the seat issued so far is fenced, the renewal too; a retry after a lost answer still succeeds.
    assert client.call("GET", "/v1/room-members/capabilities", grant=grant) == (403, RENEW)
    assert client.call("GET", "/v1/room-members/capabilities", grant=renewed["grant"]) == (403, RENEW)
    assert client.call("POST", "/v1/room-members/grants/refresh", {}, grant=renewed["grant"]) == (403, RENEW)
    assert client.call("POST", "/v1/room-members/grants/revoke", {}, grant=grant) == revoked
    assert client.call("POST", "/v1/room-members/grants/revoke", {}, grant="x.y") == (401, INVALID)

    # A new invitation re-seats the member: its grant is issued after the fence.
    status, again = client.call("POST", "/v1/room-members/invitations", ROOM, key=True)
    assert status == 201
    assert client.call("GET", "/v1/room-members/capabilities", grant=again["grant"])[0] == 200
    # The seat is live again, but a grant from before the fence stays fenced.
    assert client.call("GET", "/v1/room-members/capabilities", grant=grant) == (403, RENEW)


def test_an_invitation_is_refused_with_main_s_reasons(gateway) -> None:
    client, _home = gateway("approvals:\n  mode: \"off\"\n")
    bad = "invalid_room_invitation"
    assert client.call("POST", "/v1/room-members/invitations", {"room_id": "r"}, key=True) == (
        400, _error("Invitation is missing required room authority fields.", "invalid_request_error", bad))
    extra = client.call("POST", "/v1/room-members/invitations", {**ROOM, "extra": 1}, key=True)
    assert extra[0] == 400 and extra[1]["error"]["code"] == bad
    assert client.call("POST", "/v1/room-members/invitations", raw=b"{", key=True) == (
        400, _error("Invalid JSON in request body", "invalid_request_error", None))
    assert client.call("POST", "/v1/room-members/invitations", [1], key=True) == (
        400, _error("Request body must be a JSON object", "invalid_request_error", None))
    assert client.call("POST", "/v1/room-members/invitations", {**ROOM, "ttl_seconds": 30}, key=True) == (
        400, _error("ttl_seconds must be between 60 and 86400", "invalid_request_error", bad))
    # A remote turn must never run unprompted: a profile whose approvals are off seats no room member.
    assert client.call("POST", "/v1/room-members/invitations", ROOM, key=True) == (
        400, _error("remote room execution requires manual or smart approvals", "invalid_request_error", bad))


MAIN_READS = """
import json, sys, time
data = json.load(sys.stdin)
from gateway import hosted_rooms
from gateway.hosted_room_peer import GatewayRoomCatalog, decode_room_grant, gateway_room_grant_secret
from persistence_assembly import open_persistence, profile_scope
claims = decode_room_grant(gateway_room_grant_secret(), data["grant"], permission="dispatch")
catalog = GatewayRoomCatalog.from_mapping(data["catalog"])
with open_persistence(profile_scope()) as store:
    current = hosted_rooms.peer_room_grant_is_current(store, placement="shared", claims=claims)
    revoked = hosted_rooms.room_grant_is_revoked(store, placement="shared", claims=claims)
print(json.dumps({"claims": claims, "install": hosted_rooms.local_authority_gateway_id(),
                  "digest": catalog.execution_policy.policy_digest, "current": current, "revoked": revoked}))
"""


@requires_baseline
def test_main_verifies_the_grant_catalog_and_seat_this_gateway_minted(gateway) -> None:
    client, home = gateway("approvals:\n  mode: manual\n" + LINK)
    status, invitation = client.call("POST", "/v1/room-members/invitations", {**ROOM, "status_ttl_seconds": 7200},
                                     key=True)
    assert status == 201
    main = run_baseline(MAIN_READS, invitation, home=str(home))
    assert {k: main["claims"][k] for k in ROOM} == ROOM
    assert main["claims"]["target_install_id"] == main["install"] and main["claims"]["target_profile"] == "default"
    assert main["claims"]["execution_policy_digest"] == main["digest"]
    assert sorted(main["claims"]["permissions"]) == ["approve", "dispatch", "status", "stop"]
    assert main["current"] is True and main["revoked"] is False
    assert client.call("POST", "/v1/room-members/grants/revoke", {}, grant=invitation["grant"])[0] == 200
    after = run_baseline(MAIN_READS, invitation, home=str(home))
    assert after["current"] is False and after["revoked"] is True, (after, _grant_rows(home), main["claims"])


def _grant_rows(home: Path) -> dict[str, Any]:
    """The member's fence and reservation rows, for a failure to name its cause."""
    import sqlite3

    with closing(sqlite3.connect(home / "shared-state.db")) as db:
        return {"fences": db.execute("SELECT scope_key, expires_at, revoked_before FROM hosted_room_revoked_grants")
                .fetchall(),
                "reservations": db.execute("SELECT room_id, member_id, expires_at, revoked_at FROM"
                                           " hosted_room_peer_reservations").fetchall(),
                "now": time.time()}


def _rpc(home: Path, method: str, **params: object) -> dict[str, Any]:
    """One call as the desktop makes it on this gateway's socket: the whole JSON-RPC reply."""
    from tests.e2e.test_bot_relay_gateway import _rpc as desktop_call

    return desktop_call(home, method, **params)


def test_the_operator_lends_an_agent_to_a_group_on_another_computer_and_takes_it_back(gateway) -> None:
    """main's groups.peer.invite / groups.peer.revoke (gateway/session_group_peers.py): the desktop asks the member's
    gateway for a grant, carries it to the room's home, and can fence the seat again."""
    client, home = gateway("approvals:\n  mode: manual\n" + LINK)
    link = _rpc(home, "groups.roomLink")["result"]["link"]
    assert link["enabled"] is True and link["profile"] == "default"
    assert link["endpoint_url"] == "https://member.example.test/hermes"
    catalog = json.loads(link["catalog"])

    refused = _rpc(home, "groups.peer.invite", **{**ROOM, "authority_epoch": 0})["error"]
    assert refused["data"]["reason"] == "invalid_params"
    granted = _rpc(home, "groups.peer.invite", **ROOM, ttl_seconds=600)["result"]
    assert granted["target_profile"] == "default" and granted["endpoint_url"] == link["endpoint_url"]
    assert json.loads(granted["catalog"]) == catalog   # the catalog the room's home pins, byte for byte
    assert 0 < granted["expires_at"] - time.time() <= 600 and granted["status_expires_at"] == granted["expires_at"]

    # The grant is the one the HTTP routes honour: the room's home reads the same catalog with it.
    status, read = client.call("GET", "/v1/room-members/capabilities", grant=granted["grant"])
    assert status == 200 and read["catalog"] == catalog and read["member_id"] == ROOM["member_id"]

    assert _rpc(home, "groups.peer.revoke", grant="x.y")["error"]["data"]["reason"] == "invalid_room_grant"
    assert _rpc(home, "groups.peer.revoke", grant=granted["grant"])["result"] == {"ok": True}
    assert client.call("GET", "/v1/room-members/capabilities", grant=granted["grant"]) == (403, RENEW)


@pytest.mark.parametrize(("config", "reason"), [
    ("approvals:\n  mode: \"off\"\n" + LINK, "execution_policy_unsupported"),   # a remote turn never runs unprompted
    ("approvals:\n  mode: manual\n", "endpoint_required"),                      # nowhere for the room to reach it
])
def test_a_gateway_that_cannot_seat_its_agent_says_why(gateway, config: str, reason: str) -> None:
    _client, home = gateway(config)
    assert _rpc(home, "groups.roomLink")["result"]["link"] == {"enabled": False, "reason": reason}
    refused = _rpc(home, "groups.peer.invite", **ROOM)["error"]
    assert refused["data"]["reason"] == "room_link_unavailable" and reason in refused["message"]


def _registered(home: Path, member: Path, *, room: str = "room-across") -> tuple[dict[str, Any], dict[str, Any]]:
    """A group on *home* with its own agent and *member*'s, pinned to the catalog *member* offers now, and the grant
    *member* mints for that seat: (the group, the grant)."""
    link = _rpc(member, "groups.roomLink")["result"]["link"]
    catalog = json.loads(link["catalog"])
    scout = {"profile": "default", "handle": "scout", "display_name": "Scout",
             "peer": {"member_id": "scout", "installation_id": catalog["installation_id"],
                      "capability_digest": catalog["catalog_digest"]}}
    group = _rpc(home, "groups.create", room_id=room, name="Across computers",
                 members=[{"profile": "default", "handle": "hermes", "display_name": "Hermes"}, scout])["result"]
    authority = "install:" + (home / "install_id").read_text().strip()
    granted = _rpc(member, "groups.peer.invite", room_id=room, home_install_id=authority,
                   authority_gateway_id=authority, authority_epoch=group["epoch"], member_id="scout",
                   ttl_seconds=600)["result"]
    return group, granted


def _register(home: Path, granted: dict[str, Any], *, room: str = "room-across", **changes: object) -> dict[str, Any]:
    return _rpc(home, "groups.peer.register", **{
        "room_id": room, "member_id": "scout", "target_profile": granted["target_profile"], "grant": granted["grant"],
        "target_url": granted["endpoint_url"], "catalog": granted["catalog"], **changes})


def _links(home: Path) -> list[tuple[Any, ...]]:
    import sqlite3

    with sqlite3.connect(home / "state.db") as db:
        return db.execute("SELECT room_id, member_id, target_url, target_profile, grant, catalog_json,"
                          " cancellation_scope_id, trace_id, transport_security, status"
                          " FROM hosted_room_links").fetchall()


def test_a_group_seats_its_member_on_another_computer_after_that_gateway_answers_for_the_grant(gateway) -> None:
    """main's groups.peer.register (gateway/session_group_peers.register): the home binds the grant only to the member
    it pinned, for that catalog and endpoint, after a live probe of the member's gateway; the route keeps its identity
    when a fresh grant replaces the first."""
    _member_client, member = gateway("approvals:\n  mode: manual\ngateway:\n  room_link_url: http://127.0.0.1:{port}\n")
    _home_client, home = gateway("approvals:\n  mode: manual\n")
    group, granted = _registered(home, member)
    # Every seat is one the home drives: its own agent, and the member pinned to the other computer's gateway.
    assert group["local"] is True and group["members"][1]["peer"]["member_id"] == "scout"

    # Another member, another profile, another endpoint or a catalog the gateway did not seal: refused unprobed.
    assert _register(home, granted, member_id="hermes")["error"]["data"]["reason"] == "peer_target_mismatch"
    assert _register(home, granted, target_profile="work")["error"]["data"]["reason"] == "peer_target_mismatch"
    moved = granted["endpoint_url"].replace("127.0.0.1", "localhost")
    assert _register(home, granted, target_url=moved)["error"]["data"]["reason"] == "peer_target_mismatch"
    assert _register(home, granted, catalog="{}")["error"]["data"]["reason"] == "invalid_params"
    assert _register(home, granted, grant="x.y")["error"]["data"]["reason"] == "invalid_room_grant"
    assert _links(home) == []

    answer = _register(home, granted)["result"]
    catalog = json.loads(granted["catalog"])
    assert answer == {"registered": True, "mode": "direct", "transport_security": "loopback",
                      "target_install_id": catalog["installation_id"], "target_profile": "default"}
    authority = "install:" + (home / "install_id").read_text().strip()
    trace = "trace-" + hashlib.sha256("\0".join((authority, "room-across", "scout")).encode()).hexdigest()[:32]
    assert _links(home) == [("room-across", "scout", granted["endpoint_url"], "default", granted["grant"],
                             granted["catalog"], "cancel-room-across", trace, "loopback", "ready")]

    # A fresh grant for the same seat replaces the route and keeps its identity.
    again = _rpc(member, "groups.peer.invite", room_id="room-across", home_install_id=authority,
                 authority_gateway_id=authority, authority_epoch=group["epoch"], member_id="scout",
                 ttl_seconds=900)["result"]
    assert _register(home, again)["result"]["registered"] is True
    (link,) = _links(home)
    assert link[4] == again["grant"] and link[6:8] == ("cancel-room-across", trace)

    # The member's gateway takes the seat back: the home learns it at the next registration.
    assert _rpc(member, "groups.peer.revoke", grant=again["grant"])["result"] == {"ok": True}
    assert _register(home, again)["error"]["data"]["reason"] == "room_reauthorization_required"


def test_a_member_gateway_that_does_not_answer_is_not_seated(gateway) -> None:
    member_client, member = gateway("approvals:\n  mode: manual\ngateway:\n  room_link_url: http://127.0.0.1:{port}\n")
    _home_client, home = gateway("approvals:\n  mode: manual\n")
    _group, granted = _registered(home, member)
    assert member_client.proc is not None
    member_client.proc.terminate()   # the member's computer went away after minting
    member_client.proc.wait(timeout=30)
    refused = _register(home, granted)["error"]
    assert refused["data"].get("reason") == "peer_unreachable", refused
    assert _links(home) == []


MEMBER = "approvals:\n  mode: manual\n  timeout: 120\ngateway:\n  room_link_url: http://127.0.0.1:{port}\n"
RM = {"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf /tmp/hermes-room-peer-nothing-here"}}]}


def _until(check: Callable[[], Any], timeout: float = 60) -> Any:
    deadline = time.monotonic() + timeout
    while not (found := check()):
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.1)
    return found


def _moved(stream: Any, room: str, seconds: float) -> bool:
    """Whether a `groups.changed` naming *room* arrives on the desktop's server stream within *seconds*."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if any(e["room_ids"] == [room] for e in _server_events(stream, "groups.changed", deadline - time.monotonic())):
            return True
    return False


def _changes(stream: Any, seconds: float) -> list[dict[str, Any]]:
    """Every `groups.changed` on the desktop's server stream within *seconds* (waits them all out)."""
    found, deadline = [], time.monotonic() + seconds
    while (left := deadline - time.monotonic()) > 0:
        found += _server_events(stream, "groups.changed", left)
    return found


def _log(home: Path) -> dict[str, Any]:
    return _rpc(home, "groups.log", room_id="room-across")["result"]


def test_a_member_on_another_computer_answers_in_the_group_and_asks_its_approval_there(gateway, tmp_path) -> None:
    """main's peer transport (tui_gateway/hosted_room_peer_transport.py + hosted_room_peer_http.py): the home sends
    the turn to the member's gateway under its grant, shows the member's approval in the group, answers it once, and
    publishes the member's reply as the member's message."""
    from tests.e2e import fake_provider

    model = fake_provider.serve([RM, {"text": "Scout: nothing to remove, all clear."}], tmp_path / "requests.jsonl")
    try:
        _member_client, member = gateway(MEMBER, model.server_address[1])
        _home_client, home = gateway("approvals:\n  mode: manual\n")
        group, granted = _registered(home, member)
        assert _register(home, granted)["result"]["registered"] is True
        with _server_stream(home) as stream:
            sent = _rpc(home, "groups.send", room_id="room-across", epoch=group["epoch"],
                        revision=group["revision"], request="ask-scout", text="@scout please tidy the temp folder")
            assert sent["result"] == {"seq": 1, "duplicate": False}
            # main's groups.changed: an open page hears of the post, then of the member's approval, by push.
            assert _server_events(stream, "groups.changed", 30) == [{"kind": "groups.changed", "room_ids": None}]
            assert _moved(stream, "room-across", 60)

        def approval() -> dict[str, Any] | None:
            activity = _log(home)["activity"] or {}
            answering = activity.get("answering") or {}
            return activity if answering.get("approvals") else None

        activity = _until(approval)
        assert activity["member"] == "scout"
        (asked,) = activity["answering"]["approvals"]
        assert "rm -rf /tmp/hermes-room-peer-nothing-here" in asked["detail"] and asked["choices"] == ["once", "deny"]
        stale = _rpc(home, "groups.approve", room_id="room-across", task=activity["task"], attempt=1, prompt="other",
                     decision="once")
        assert stale["error"]["data"]["kind"] == "conflict"
        assert _rpc(home, "groups.approve", room_id="room-across", task=activity["task"], attempt=1,
                    prompt=asked["prompt"], decision="once")["result"] == {"ok": True}

        log = _until(lambda: (lambda log: log if not log["pending"] else None)(_log(home)))
        replies = [(e["kind"], e["author"], e["label"], e["text"]) for e in log["events"]]
        assert replies == [("message.user", replies[0][1], "You", "@scout please tidy the temp folder"),
                           ("message.member", "scout", "Scout", "Scout: nothing to remove, all clear."),
                           ("turn.settled", replies[2][1], replies[2][2], "")]
        # The turn ran on the member's computer, in its hidden room conversation, with the group's prompt.
        asked_model = [r for r in fake_provider.requests(tmp_path / "requests.jsonl") if r["body"].get("tools")]
        assert any("please tidy the temp folder" in json.dumps(r["body"]["messages"]) for r in asked_model)
    finally:
        model.shutdown()
        model.server_close()


def test_a_member_on_another_computer_is_not_sent_files(gateway, tmp_path) -> None:
    """main: a route that cannot carry files fails that member's turn before anything is sent
    (attachments_unsupported_on_route)."""
    from tests.e2e import fake_provider

    model = fake_provider.serve([{"text": "never asked"}], tmp_path / "requests.jsonl")
    try:
        _member_client, member = gateway(MEMBER, model.server_address[1])
        _home_client, home = gateway("approvals:\n  mode: manual\n")
        group, granted = _registered(home, member)
        assert _register(home, granted)["result"]["registered"] is True
        upload = _rpc(home, "groups.upload", room_id="room-across", upload_id="u1", name="notes.txt",
                      mime="text/plain", data="aGVsbG8=")["result"]
        _rpc(home, "groups.send", room_id="room-across", epoch=group["epoch"], revision=group["revision"],
             request="with-file", text="@scout read this", files=[upload["attachment_id"]])
        log = _until(lambda: (lambda log: log if not log["pending"] else None)(_log(home)))
        assert [(e["kind"], e["text"]) for e in log["events"]] == [
            ("message.user", "@scout read this"), ("turn.failed", "Agent could not reply.")]
        assert not (tmp_path / "requests.jsonl").exists() or not fake_provider.requests(tmp_path / "requests.jsonl")
    finally:
        model.shutdown()
        model.server_close()


def _owed(home: Path) -> list[tuple[Any, ...]]:
    import sqlite3

    with sqlite3.connect(home / "state.db") as db:
        return db.execute("SELECT member_id, held FROM hosted_room_owed_revokes").fetchall()


def test_a_turn_its_member_s_computer_lost_ends_a_held_one_is_discarded_and_disband_gives_the_grant_back(
        gateway, tmp_path) -> None:
    """main: a member gateway that restarted mid-turn lost the run (main's member reports it `unknown`; this one no
    longer has it but still maps the attempt's key to it), so the turn ends as interrupted there. A turn held while
    the member's computer was away is Discarded once it is back, which first closes the attempt's key there so it
    never starts (adf8ecd5d4). Disband turns every route's grant into a revoke the home owes and pays it at the
    member's gateway (8eb5ea845a)."""
    from tests.e2e import fake_provider

    model = fake_provider.serve([RM, {"text": "never published"}], tmp_path / "requests.jsonl")
    try:
        member_side = gateway(MEMBER, model.server_address[1])
        member_client, member = member_side
        _home_client, home = gateway("approvals:\n  mode: manual\n")
        group, granted = _registered(home, member)
        assert _register(home, granted)["result"]["registered"] is True
        _rpc(home, "groups.send", room_id="room-across", epoch=group["epoch"], revision=group["revision"],
             request="ask-scout", text="@scout please tidy the temp folder")
        _until(lambda: ((_log(home)["activity"] or {}).get("answering") or {}).get("approvals"))

        assert member_client.proc is not None
        member_client.proc.terminate()   # the member's computer restarts while its run waits on the approval
        member_client.proc.wait(timeout=30)
        member_side = gateway(MEMBER, model.server_address[1], again=member_side)
        log = _until(lambda: (lambda log: log if not log["pending"] else None)(_log(home)))
        assert [(e["kind"], e["text"]) for e in log["events"]] == [
            ("message.user", "@scout please tidy the temp folder"), ("turn.failed", "Agent could not reply.")]

        # Away when the next turn is sent: held. Back, Discard closes the attempt's key there; it never runs.
        member_side[0].proc.terminate()
        member_side[0].proc.wait(timeout=30)
        latest = log["group"]
        _rpc(home, "groups.send", room_id="room-across", epoch=latest["epoch"], revision=latest["revision"],
             request="ask-again", text="@scout are you back?")
        held = _until(lambda: (lambda a: a if a.get("held") else None)(_log(home)["activity"] or {}))
        assert (held["member"], held["attempt"]) == ("scout", 1)
        back, _ = gateway(MEMBER, model.server_address[1], again=member_side)
        assert _rpc(home, "groups.discard", room_id="room-across", task=held["task"], attempt=1)["result"] == {
            "ok": True}
        log = _until(lambda: (lambda log: log if not log["pending"] else None)(_log(home)))
        assert [(e["kind"], e["text"]) for e in log["events"]][2:] == [
            ("message.user", "@scout are you back?"), ("turn.deferred", "Turn deferred"),
            ("turn.cancelled", "Discarded")]
        assert back.call("POST", "/v1/room-members/runs/close", {"task_id": held["task"], "execution_generation": 1},
                         grant=granted["grant"]) == (200, {"object": "hermes.room_member.run_close", "closed": True})

        latest = _log(home)["group"]
        version = {k: latest[k] for k in ("room_id", "epoch", "revision", "latest")}
        assert _rpc(home, "groups.disband", **version)["result"] == {"ok": True}
        assert _links(home) == []
        _until(lambda: _owed(home) == [])   # paid at the member's gateway
        assert back.call("GET", "/v1/room-members/capabilities", grant=granted["grant"]) == (403, RENEW)
    finally:
        model.shutdown()
        model.server_close()


def test_a_member_whose_access_ended_is_seated_again_and_retry_finds_its_run_again(gateway, tmp_path) -> None:
    """main: a member whose gateway stopped accepting the grant mid-turn shows as needing reauthorization and its turn
    is held; Retry is refused until the member's gateway answers for the grant, then reopens the same attempt
    (`_retry_deferred`): the home watches the run that was already going there, so the agent never runs the prompt
    twice. The group reports each pinned member's route (main's groups.state peer_routes) and when its grant stops
    starting turns, which the desktop renews before."""
    from tests.e2e import fake_provider

    model = fake_provider.serve([RM, {"text": "Scout: tidied."}], tmp_path / "requests.jsonl")
    try:
        _member_client, member = gateway(MEMBER, model.server_address[1])
        _home_client, home = gateway("approvals:\n  mode: manual\n")
        group, granted = _registered(home, member)
        assert _log(home)["peers"] == [{"member_id": "scout", "status": "missing", "renew_by": None}]
        assert _register(home, granted)["result"]["registered"] is True
        (route,) = _log(home)["peers"]
        assert route["status"] == "ready" and time.time() < route["renew_by"] <= time.time() + 600
        _rpc(home, "groups.send", room_id="room-across", epoch=group["epoch"], revision=group["revision"],
             request="ask-scout", text="@scout please tidy the temp folder")
        first = _until(lambda: ((_log(home)["activity"] or {}).get("answering") or {}).get("approvals"))

        # The member's gateway takes the seat back while the run waits on its approval.
        assert _rpc(member, "groups.peer.revoke", grant=granted["grant"])["result"] == {"ok": True}
        held = _until(lambda: (lambda a: a if a.get("held") else None)(_log(home)["activity"] or {}))
        assert (held["member"], held["attempt"]) == ("scout", 1)
        assert [p["status"] for p in _log(home)["peers"]] == ["needs_reauthorization"]
        # Without access the member's gateway cannot answer for the attempt: Retry is refused with main's reason.
        refused = _rpc(home, "groups.retry", room_id="room-across", task=held["task"], attempt=1)["error"]
        assert (refused["data"]["kind"], refused["data"]["reason"]) == ("conflict", "room_reauthorization_required")
        assert (_log(home)["activity"] or {}).get("held") is True

        # Seated again (what the desktop does by itself), Retry reopens attempt 1: the same run, the same approval.
        authority = "install:" + (home / "install_id").read_text().strip()
        again = _rpc(member, "groups.peer.invite", room_id="room-across", home_install_id=authority,
                     authority_gateway_id=authority, authority_epoch=group["epoch"], member_id="scout",
                     ttl_seconds=600)["result"]
        assert _register(home, again)["result"]["registered"] is True
        assert [p["status"] for p in _log(home)["peers"]] == ["ready"]
        assert _rpc(home, "groups.retry", room_id="room-across", task=held["task"], attempt=1)["result"] == {
            "ok": True}
        activity = _until(lambda: (lambda a: a if (a.get("answering") or {}).get("approvals") else None)(
            _log(home)["activity"] or {}))
        assert activity["attempt"] == 1 and activity["answering"]["approvals"] == first
        assert _rpc(home, "groups.approve", room_id="room-across", task=held["task"], attempt=1,
                    prompt=first[0]["prompt"], decision="once")["result"] == {"ok": True}
        log = _until(lambda: (lambda log: log if not log["pending"] else None)(_log(home)))
        assert [(e["kind"], e["text"]) for e in log["events"]][-2:] == [
            ("message.member", "Scout: tidied."), ("turn.settled", "")]
        # One run: the model was asked for the tool call, then again with its result, in one conversation.
        asked = [r for r in fake_provider.requests(tmp_path / "requests.jsonl") if r["body"].get("tools")]
        assert len(asked) == 2 and any(m.get("role") == "tool" for m in asked[1]["body"]["messages"])
    finally:
        model.shutdown()
        model.server_close()


def test_retry_runs_a_turn_held_while_the_member_s_computer_was_away_once_it_is_back(gateway, tmp_path) -> None:
    """main `_retry_deferred`: the held attempt is admitted under its own key when Retry finds the member's gateway
    answering, and the member's reply is published as usual."""
    from tests.e2e import fake_provider

    model = fake_provider.serve([{"text": "Scout: here now."}], tmp_path / "requests.jsonl")
    try:
        member_side = gateway(MEMBER, model.server_address[1])
        member_client, member = member_side
        _home_client, home = gateway("approvals:\n  mode: manual\n")
        group, granted = _registered(home, member)
        assert _register(home, granted)["result"]["registered"] is True
        assert member_client.proc is not None
        member_client.proc.terminate()
        member_client.proc.wait(timeout=30)
        with _server_stream(home) as stream:
            _rpc(home, "groups.send", room_id="room-across", epoch=group["epoch"], revision=group["revision"],
                 request="ask-scout", text="@scout are you there?")
            assert _moved(stream, "room-across", 60)   # the turn was held
            held = _until(lambda: (lambda a: a if a.get("held") else None)(_log(home)["activity"] or {}))
            # Held, the group stays quiet: the driver looks again every few seconds but nothing moved.
            assert _changes(stream, 7) == []
        gateway(MEMBER, model.server_address[1], again=member_side)
        assert _rpc(home, "groups.retry", room_id="room-across", task=held["task"], attempt=1)["result"] == {
            "ok": True}
        log = _until(lambda: (lambda log: log if not log["pending"] else None)(_log(home)))
        assert [(e["kind"], e["text"]) for e in log["events"]] == [
            ("message.user", "@scout are you there?"), ("turn.deferred", "Turn deferred"),
            ("message.member", "Scout: here now."), ("turn.settled", "")]
        assert len(fake_provider.requests(tmp_path / "requests.jsonl")) == 1   # one run, never two
    finally:
        model.shutdown()
        model.server_close()


def test_retry_waits_for_the_member_s_computer_and_ends_a_turn_an_earlier_discard_closed_there(gateway,
                                                                                              tmp_path) -> None:
    """main `_retry_peer`: Retry of a held turn whose member's computer is away is refused (peer_unreachable) and the
    turn stays held. When that computer is back and the attempt's key was already closed there (a Discard that went
    through but whose answer was lost), the replayed admission is refused, the close is confirmed, and the turn ends
    as discarded: the agent never runs it."""
    from tests.e2e import fake_provider

    model = fake_provider.serve([{"text": "never asked"}], tmp_path / "requests.jsonl")
    try:
        member_side = gateway(MEMBER, model.server_address[1])
        member_client, member = member_side
        _home_client, home = gateway("approvals:\n  mode: manual\n")
        group, granted = _registered(home, member)
        assert _register(home, granted)["result"]["registered"] is True
        assert member_client.proc is not None
        member_client.proc.terminate()
        member_client.proc.wait(timeout=30)
        _rpc(home, "groups.send", room_id="room-across", epoch=group["epoch"], revision=group["revision"],
             request="ask-scout", text="@scout are you there?")
        held = _until(lambda: (lambda a: a if a.get("held") else None)(_log(home)["activity"] or {}))
        refused = _rpc(home, "groups.retry", room_id="room-across", task=held["task"], attempt=1)["error"]
        assert (refused["data"]["kind"], refused["data"]["reason"]) == ("busy", "peer_unreachable")
        assert (_log(home)["activity"] or {}).get("held") is True

        back, _ = gateway(MEMBER, model.server_address[1], again=member_side)
        assert back.call("POST", "/v1/room-members/runs/close", {"task_id": held["task"], "execution_generation": 1},
                         grant=granted["grant"]) == (
            200, {"object": "hermes.room_member.run_close", "closed": True})
        assert _rpc(home, "groups.retry", room_id="room-across", task=held["task"], attempt=1)["result"] == {
            "ok": True}
        log = _until(lambda: (lambda log: log if not log["pending"] else None)(_log(home)))
        assert [(e["kind"], e["text"]) for e in log["events"]] == [
            ("message.user", "@scout are you there?"), ("turn.deferred", "Turn deferred"),
            ("turn.cancelled", "Discarded")]
        assert not (tmp_path / "requests.jsonl").exists() or not fake_provider.requests(tmp_path / "requests.jsonl")
    finally:
        model.shutdown()
        model.server_close()


def test_disband_finishes_while_the_member_s_computer_is_away_and_owes_its_grant(gateway) -> None:
    member_client, member = gateway(MEMBER)
    _home_client, home = gateway("approvals:\n  mode: manual\n")
    group, granted = _registered(home, member)
    assert _register(home, granted)["result"]["registered"] is True
    # A second invitation is still on its way to the home when the group is disbanded (main 2bca97130a).
    authority = "install:" + (home / "install_id").read_text().strip()
    in_flight = _rpc(member, "groups.peer.invite", room_id="room-across", home_install_id=authority,
                     authority_gateway_id=authority, authority_epoch=group["epoch"], member_id="scout",
                     ttl_seconds=900)["result"]
    assert member_client.proc is not None
    member_client.proc.terminate()
    member_client.proc.wait(timeout=30)
    # A turn for it now reaches nothing: held, and the member shows as away (main's `unavailable` route).
    _rpc(home, "groups.send", room_id="room-across", epoch=group["epoch"], revision=group["revision"],
         request="ask-scout", text="@scout are you there?")
    held = _until(lambda: (lambda a: a if a.get("held") else None)(_log(home)["activity"] or {}))
    assert held["member"] == "scout"
    log = _log(home)
    assert [p["status"] for p in log["peers"]] == ["unavailable"]
    # Stop ends the discussion here even though the member's computer cannot confirm it; then Disband finishes.
    assert _rpc(home, "groups.stop", room_id="room-across", epoch=group["epoch"],
                discussion=log["pending"][0])["result"] == {"ok": True}
    latest = _until(lambda: (lambda page: page if not page["pending"] else None)(_log(home)))["group"]
    version = {k: latest[k] for k in ("room_id", "epoch", "revision", "latest")}
    assert _rpc(home, "groups.disband", **version)["result"] == {"ok": True}
    assert _links(home) == [] and _owed(home) == [("scout", 0)]   # kept until its gateway answers
    # Handed in after the end: refused, and owed back too, unprobed.
    assert _register(home, in_flight)["error"]["data"]["reason"] == "room_not_found"
    assert _owed(home) == [("scout", 0), ("scout", 0)]


def test_a_group_is_replicated_promoted_on_the_replica_and_its_old_host_demoted(gateway) -> None:
    """main's groups.replicate / replica_state / promote / demote (gateway/hosted_room_replicas.py): a gateway keeps a
    copy of a group another hosts, page by page; when the host is gone the copy continues HERE at the next epoch
    (authority.claimed), and the old host, shown that epoch, hands the group over (authority.lost) and can no longer
    change it."""
    _a_client, host = gateway("approvals:\n  mode: manual\n")
    _b_client, replica = gateway("approvals:\n  mode: manual\n")
    pin = {"member_id": "far", "installation_id": "install:" + "f" * 32, "capability_digest": "e" * 64}
    _rpc(host, "groups.create", room_id="room-copy", name="Copied", members=[
        {"profile": "default", "handle": "hermes", "display_name": "Hermes"},
        {"profile": "default", "handle": "far", "display_name": "Far", "peer": pin}])["result"]
    for purpose in ("Plan the garden", "Plan the orchard"):   # two log events, no model needed
        latest = _rpc(host, "groups.log", room_id="room-copy")["result"]["group"]
        observed = {k: latest[k] for k in ("room_id", "epoch", "revision", "latest")}
        assert "result" in _rpc(host, "groups.configure", observed=observed, request=purpose.replace(" ", "-"),
                                settings={"purpose": purpose, "notes": "", "routing": "everyone",
                                          "lead_member_id": ""})

    stored = 0
    while True:   # the replica pulls pages until it has the whole log
        page = _rpc(host, "groups.page", room_id="room-copy", after=stored, limit=1)["result"]
        kept = _rpc(replica, "groups.replicate", **page)["result"]
        assert kept["stored_seq"] == stored + len(page["events"])
        stored = kept["stored_seq"]
        if kept["caught_up"]:
            break
    assert _rpc(replica, "groups.replicate", **page)["result"]["ingested"] == 0   # a retried page changes nothing
    state = _rpc(replica, "groups.replicaState", room_id="room-copy")["result"]
    host_id = "install:" + (host / "install_id").read_text().strip()
    assert (state["authority_gateway_id"], state["authority_epoch"], state["last_seq"]) == (host_id, 1, stored)
    assert _rpc(replica, "groups.list")["result"]["groups"] == []   # a copy, not a group this gateway hosts

    refused = _rpc(replica, "groups.promote", room_id="room-copy")["error"]
    assert refused["data"]["reason"] == "confirmation_required"
    promoted = _rpc(replica, "groups.promote", room_id="room-copy", confirm=True)["result"]
    replica_id = "install:" + (replica / "install_id").read_text().strip()
    assert promoted == {"room_id": "room-copy", "authority_gateway_id": replica_id, "authority_epoch": 2,
                        "previous_gateway_id": host_id, "previous_epoch": 1, "claim_seq": stored + 1}
    (moved,) = _rpc(replica, "groups.list")["result"]["groups"]
    assert (moved["room_id"], moved["epoch"], moved["authority"]) == ("room-copy", 2, replica_id)
    log = _rpc(replica, "groups.log", room_id="room-copy")["result"]
    assert [e["kind"] for e in log["events"]][-1] == "authority.claimed"

    # The old host comes back and is shown the newer epoch: it hands the group over, twice the same.
    stale = _rpc(host, "groups.demote", room_id="room-copy", observed_gateway_id=replica_id, observed_epoch=1)
    assert stale["error"]["data"]["reason"] == "replica_epoch_regression"
    handed = {"room_id": "room-copy", "authority_gateway_id": replica_id, "authority_epoch": 2}
    assert _rpc(host, "groups.demote", room_id="room-copy", observed_gateway_id=replica_id,
                observed_epoch=2)["result"] == {**handed, "idempotent": False}
    assert _rpc(host, "groups.list")["result"]["groups"] == []
    refused = _rpc(host, "groups.send", room_id="room-copy", epoch=1, revision=latest["revision"] + 1,
                   request="two", text="@hermes again")["error"]
    assert refused["data"]["kind"] == "conflict"   # 'This group is unavailable on this gateway.'
    assert stored == 2
