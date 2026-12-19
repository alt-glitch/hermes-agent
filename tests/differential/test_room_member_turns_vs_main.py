"""A member turn a group chat on another install starts on this gateway, driven by main's own home side.

main (gateway/platforms/api_server_room_dispatch.py, api_server_runs.py room paths, api_server_room_grants.py
`runs/close`): with the grant a member gateway minted, the room's home posts `/v1/runs` with exactly `input` and
`hosted_room_dispatch` under `Idempotency-Key: room:<task>:<generation>`; the turn runs in the seat's hidden
`Group: <room>` conversation under the execution policy it was seated with. The grant reads the run's status, answers
its approval (once or deny only, the exact request), and closes an attempt's key so that attempt never starts. A
replay of the key answers the first run; a changed policy or catalog asks for a new seat; a revoked grant does nothing.
The API key never sees a seat's runs.

Each side runs its real gateway (`hermes gateway run`) on its own home with a fake model that asks for `rm -rf` on a
path that does not exist, then answers. The home is main's `PeerRunsHTTPClient` (tui_gateway/hosted_room_peer_http.py)
in main's interpreter, so what the rewrite answers is read by the code that reads it in the field. Ids, digests and
instants are folded to placeholders; everything else must be equal. Skipped unless main's checkout and interpreter are
named (`HERMES_MAIN`, `HERMES_BASELINE`).
"""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import KEY, _free_port, _seed, start, stop
from tests.differential.baseline import requires_baseline, run_baseline
from tests.e2e import fake_provider

pytestmark = [requires_main, requires_baseline, pytest.mark.platforms("posix")]

RM = {"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf /tmp/hermes-room-diff-nothing-here"}}]}
SCRIPT = [RM, {"text": "Scribe: the plan is sound."}]
ROOM = {"room_id": "room-7", "home_install_id": "install-" + "a" * 32, "authority_gateway_id": "install-" + "a" * 32,
        "authority_epoch": 1, "member_id": "member-scribe"}

HOME = r"""
import hashlib, json, sys, time, urllib.error, urllib.request
from tui_gateway.hosted_room_peer_http import PeerRunsHTTPClient, PeerRunsHTTPError

data = json.load(sys.stdin)
url, key, room = data["url"], data["key"], data["room"]
seen = []


def client():
    return PeerRunsHTTPClient(base_url=url, api_key=key, poll_min_seconds=0.05, poll_max_seconds=0.2)


def note(name, call):
    try:
        seen.append([name, "ok", call()])
    except PeerRunsHTTPError as error:
        seen.append([name, "refused", {"status": error.status_code, "code": error.error_code,
                                       "not_admitted": error.not_admitted, "message": str(error)}])


def raw(name, method, path, body=None, grant=None, headers=()):
    request = urllib.request.Request(url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"HermesRoom {grant}" if grant else f"Bearer {key}",
                                              "Content-Type": "application/json", **dict(headers)})
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            seen.append([name, answer.status, json.loads(answer.read())])
    except urllib.error.HTTPError as error:
        seen.append([name, error.code, json.loads(error.read() or b"null")])


home = client()
invitation = home.issue_invitation(**room, grant_id="grant-1")
grant, catalog, profile = invitation["grant"], invitation["catalog"], invitation["target_profile"]


def dispatch(generation, prompt="Review the plan.", **changed):
    value = {"protocol_version": 2, **room, "target_install_id": catalog["installation_id"],
             "target_profile": profile, "task_id": "task-1", "execution_generation": generation,
             "source_event_seq": 3, "cancellation_scope_id": "scope-1",
             "capability_digest": catalog["catalog_digest"],
             "execution_policy_digest": catalog["execution_policy"]["policy_digest"], "trace_id": "trace-1",
             "prompt": prompt, "prompt_digest": hashlib.sha256(prompt.encode()).hexdigest()}
    return {**value, **changed}


accepted = home.dispatch(dispatch=dispatch(1), grant=grant)
seen.append(["dispatch", "ok", accepted])
session = accepted["session_id"]
where = {"room_id": room["room_id"], "profile": profile, "session_id": session, "grant": grant}
deadline = time.monotonic() + 120
while (status := home.status(**where))["status"] not in ("waiting_for_approval", "completed", "failed", "cancelled"):
    assert time.monotonic() < deadline, status
    time.sleep(0.05)
seen.append(["waiting", "ok", {k: status.get(k) for k in ("active", "status", "execution_generation")}
             | {"approval": {k: (status.get("approval") or {}).get(k) for k in ("command", "choices")}}])
request_id = (status.get("approval") or {}).get("request_id", "")
note("approve_session", lambda: home.approve_receipt(task_id="task-1", execution_generation=1, request_id=request_id,
                                                     choice="session", grant=grant))
raw("approve_all", "POST", f"/v1/runs/{accepted['run_id']}/approval",
    {"request_id": request_id, "execution_generation": 1, "choice": "always"}, grant=grant)
note("approve_once", lambda: home.approve_receipt(task_id="task-1", execution_generation=1, request_id=request_id,
                                                  choice="once", grant=grant))
while not (answer := home.history(**where)):
    assert time.monotonic() < deadline, home.status(**where)
    time.sleep(0.05)
seen.append(["answer", "ok", answer])

again = client()
note("replay", lambda: again.dispatch(dispatch=dispatch(1), grant=grant))
note("close_unused", lambda: again.close_admission(dispatch=dispatch(2), grant=grant))
note("closed_never_starts", lambda: again.dispatch(dispatch=dispatch(2), grant=grant))
note("close_started", lambda: client().close_admission(dispatch=dispatch(1), grant=grant))
note("policy_drift", lambda: client().dispatch(dispatch=dispatch(3, execution_policy_digest="0" * 64), grant=grant))
note("catalog_drift", lambda: client().dispatch(dispatch=dispatch(4, capability_digest="0" * 64), grant=grant))
raw("prompt_forged", "POST", "/v1/runs", {"hosted_room_dispatch": {**dispatch(5), "prompt_digest": "0" * 64}},
    grant=grant, headers=[("Idempotency-Key", "room:task-1:5")])
raw("extra_field", "POST", "/v1/runs", {"input": "x", "hosted_room_dispatch": dispatch(6), "session_id": "s"},
    grant=grant, headers=[("Idempotency-Key", "room:task-1:6")])
raw("wrong_key", "POST", "/v1/runs", {"hosted_room_dispatch": dispatch(6)}, grant=grant,
    headers=[("Idempotency-Key", "room:task-1:7")])
raw("other_input", "POST", "/v1/runs", {"input": "Something else.", "hosted_room_dispatch": dispatch(6)},
    grant=grant, headers=[("Idempotency-Key", "room:task-1:6")])
raw("close_bad", "POST", "/v1/room-members/runs/close", {"task_id": "task-1"}, grant=grant)
raw("api_key_sees_no_seat_run", "GET", f"/v1/runs/{accepted['run_id']}")
raw("seat_sees_its_run", "GET", f"/v1/runs/{accepted['run_id']}", grant=grant)
raw("forged_grant", "GET", f"/v1/runs/{accepted['run_id']}", grant=grant[:-2] + "xx")
note("revoke", lambda: home.revoke_grant(grant=grant))
note("revoked_dispatch", lambda: client().dispatch(dispatch=dispatch(8), grant=grant))
raw("revoked_status", "GET", f"/v1/runs/{accepted['run_id']}", grant=grant)
print(json.dumps(seen))
"""


def _norm(value: Any) -> Any:
    text = json.dumps(value)
    text = re.sub(r"run_[0-9a-f]{32}", "<run>", text)
    text = re.sub(r"[0-9a-f]{64}", "<digest>", text)
    text = re.sub(r'"[0-9a-f]{32}"', '"<hex>"', text)
    text = re.sub(r"\d{10}(\.\d+)?", "0", text)
    return json.loads(text)


def _member_sessions(home: Path) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(home / "state.db")) as db:
        return db.execute("SELECT source, title, hidden FROM sessions WHERE source = 'bot_room'").fetchall()


def _side(side: str, root: Path) -> dict[str, Any]:
    root.mkdir(parents=True)
    model = fake_provider.serve([dict(step) for step in SCRIPT], root / "requests.jsonl")
    port = _free_port()
    home = root / "home"
    _seed(home, model.server_address[1], port)
    with (home / "config.yaml").open("a") as config:
        config.write("approvals:\n  mode: manual\n  timeout: 60\n")
    proc = start(side, home, root, port)
    try:
        seen = run_baseline(HOME, {"url": f"http://127.0.0.1:{port}", "key": KEY, "room": ROOM},
                            home=str(root / "room-home"), timeout=300)
    finally:
        stop(proc)
        model.shutdown()
        model.server_close()
    asked = [r for r in fake_provider.requests(root / "requests.jsonl") if r["body"].get("tools")]
    return {"seen": {name: [outcome, _norm(body)] for name, outcome, body in seen},
            "sessions": _member_sessions(home),
            "prompt_reached_model": any("Review the plan." in json.dumps(r["body"]["messages"]) for r in asked)}


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    root = tmp_path_factory.mktemp("room-turns")
    return {side: _side(side, root / side) for side in ("main", "rewrite")}


NAMES = ("dispatch", "waiting", "approve_session", "approve_all", "approve_once", "answer", "replay", "close_unused",
         "closed_never_starts", "close_started", "policy_drift", "catalog_drift", "prompt_forged", "extra_field",
         "wrong_key", "other_input", "close_bad", "api_key_sees_no_seat_run", "seat_sees_its_run", "forged_grant",
         "revoke", "revoked_dispatch", "revoked_status")


@pytest.mark.parametrize("name", NAMES)
def test_the_home_reads_the_same_answer(sides: dict[str, dict[str, Any]], name: str) -> None:
    main, rewrite = sides["main"]["seen"][name], sides["rewrite"]["seen"][name]
    if name == "seat_sees_its_run":   # the record's shape is the runs differential's; here: the seat may read it
        main, rewrite = [main[0], main[1].get("status")], [rewrite[0], rewrite[1].get("status")]
    assert rewrite == main


def test_the_turn_ran_in_the_seat_s_hidden_room_conversation(sides: dict[str, dict[str, Any]]) -> None:
    for side in ("main", "rewrite"):
        assert sides[side]["prompt_reached_model"], side
        assert sides[side]["sessions"] == [("bot_room", "Group: room-7", 1)], side
    answer = sides["rewrite"]["seen"]["answer"]
    assert answer[0] == "ok" and answer[1][0]["content"] == "Scribe: the plan is sound."


BEFORE_RESTART = HOME.split("accepted = home.dispatch(", 1)[0] + r"""
accepted = home.dispatch(dispatch=dispatch(1), grant=grant)
where = {"room_id": room["room_id"], "profile": profile, "session_id": accepted["session_id"], "grant": grant}
deadline = time.monotonic() + 120
while home.status(**where)["status"] != "waiting_for_approval":
    assert time.monotonic() < deadline
    time.sleep(0.05)
print(json.dumps({"grant": grant, "run_id": accepted["run_id"], "dispatch": dispatch(1)}))
"""

AFTER_RESTART = r"""
import json, sys, urllib.error, urllib.request
from tui_gateway.hosted_room_peer_http import PeerRunsHTTPClient, PeerRunsHTTPError

data = json.load(sys.stdin)
url, grant, run = data["url"], data["grant"], data["run_id"]
seen = []


def raw(name, method, path, body=None):
    request = urllib.request.Request(url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"HermesRoom {grant}",
                                              "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            body = json.loads(answer.read())
            seen.append([name, answer.status, body])
            return body
    except urllib.error.HTTPError as error:
        seen.append([name, error.code, json.loads(error.read() or b"null")])
        return {}


raw("lost", "GET", f"/v1/runs/{run}")
client = PeerRunsHTTPClient(base_url=url, api_key="", poll_min_seconds=0.05, poll_max_seconds=0.2)
try:
    seen.append(["replay", "ok", client.dispatch(dispatch=data["dispatch"], grant=grant)])
except PeerRunsHTTPError as error:
    seen.append(["replay", "refused", {"status": error.status_code, "code": error.error_code}])
print(json.dumps(seen))
"""


def _restarted(side: str, root: Path) -> list[Any]:
    """The run a member's gateway lost when it restarted mid-turn, as main's home reads and acknowledges it."""
    root.mkdir(parents=True)
    model = fake_provider.serve([dict(step) for step in SCRIPT], root / "requests.jsonl")
    port = _free_port()
    home = root / "home"
    _seed(home, model.server_address[1], port)
    with (home / "config.yaml").open("a") as config:
        config.write("approvals:\n  mode: manual\n  timeout: 60\n")
    url = f"http://127.0.0.1:{port}"
    proc = start(side, home, root, port)
    try:
        before = run_baseline(BEFORE_RESTART, {"url": url, "key": KEY, "room": ROOM}, home=str(root / "room-home"),
                              timeout=300)
        stop(proc)
        proc = start(side, home, root, port)
        seen = run_baseline(AFTER_RESTART, {**before, "url": url}, home=str(root / "room-home"), timeout=300)
    finally:
        stop(proc)
        model.shutdown()
        model.server_close()
    return seen


def test_a_run_its_member_s_stop_interrupted_is_over_and_its_key_never_runs_again(tmp_path: Path) -> None:
    """main's member keeps its runs across a restart (api_server_authority_runs.run_projection): one its stop
    interrupted reads `cancelled`, so the room's home ends that turn; a replay of its key answers that run and never
    starts it again. The member's own session and admission ids, and the usage main kept, are not compared."""
    sides = {side: [[name, status, _norm({k: v for k, v in body.items()
                                          if k not in ("session_id", "admission_id", "usage")})]
                    for name, status, body in _restarted(side, tmp_path / side)] for side in ("main", "rewrite")}
    assert sides["rewrite"] == sides["main"]
