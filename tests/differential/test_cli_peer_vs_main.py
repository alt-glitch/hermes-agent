"""`hermes peer` (bare), `hermes peer add` (`set`), `hermes peer list` (`ls`), `hermes peer remove` (`rm`),
`hermes peer dm`, `hermes peer run`, `hermes peer status` and `hermes peer stop`, run by both executables
against one scripted peer gateway.

The peer is a local HTTP server answering the API routes the command uses (`/health`, `/api/sessions`,
`/api/sessions/<id>/chat`, `/v1/capabilities`, `/v1/runs...`, the `/p/<profile>/` mirror) from a script per
case: a fresh peer, one whose Bot Chat exists (hidden), a queued chat, silence replies, error answers, a body
that is not JSON, the "no such profile" verdicts. Every step's stdout, stderr and exit code must be equal, and
so must every request the peer received (method, path, bearer key, JSON body; a generated idempotency key
masked), and the registry afterwards (config.yaml's `bot_peers`, the `.env` key lines).
"""

import json
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from cli_pair import Ran, run
from main_tree import requires_main

pytestmark = requires_main

KEY = "peer-secret-key"

type Answer = tuple[int, object]
"""(status, body): a dict or list is sent as JSON, a str as it is."""


@dataclass
class Script:
    answers: dict[tuple[str, str], Answer] = field(default_factory=dict)
    seen: list[tuple[str, str, str, object]] = field(default_factory=list)


class _Peer(BaseHTTPRequestHandler):
    script: Script

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body: object = json.loads(raw) if raw else None
        except ValueError:
            body = raw.decode()
        key = self.headers.get("Authorization", "")
        idem = self.headers.get("Idempotency-Key")
        if idem is not None:
            body = {"idempotency": _GENERATED.sub("peer-<generated>", idem), "body": body}
        self.script.seen.append((self.command, self.path, key, body))
        path = self.path.split("?", 1)[0]
        status, answer = self.script.answers.get((self.command, path), (404, {"error": {"message": "no route"}}))
        data = answer.encode() if isinstance(answer, str) else json.dumps(answer).encode()
        self.send_response(status)
        if status in (301, 302, 307, 308) and isinstance(answer, dict):
            self.send_header("Location", str(answer["location"]))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _answer

    def log_message(self, *_args: object) -> None:
        pass


def _serve() -> Iterator[tuple[str, Script]]:
    script = Script()
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Peer", (_Peer,), {"script": script}))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", script
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def peer() -> Iterator[tuple[str, Script]]:
    yield from _serve()


@pytest.fixture
def elsewhere() -> Iterator[tuple[str, Script]]:
    """A second server on another origin (another port)."""
    yield from _serve()


CAPABLE = {"features": {"runs_idempotency": {"supported": True, "durable": True}}}


def _fresh(reply: str = "Disk is 40% full.") -> dict[tuple[str, str], Answer]:
    return {
        ("GET", "/health"): (200, {"status": "ok"}),
        ("GET", "/api/sessions"): (200, {"object": "list", "data": [{"id": "other", "title": "Notes"}]}),
        ("POST", "/api/sessions"): (200, {"object": "hermes.session", "session": {"id": "s1", "title": "Bot Chat"}}),
        ("POST", "/api/sessions/s1/chat"): (200, {"session_id": "s1", "message": {"role": "assistant",
                                                                                   "content": reply}}),
        ("GET", "/v1/capabilities"): (200, CAPABLE),
        ("POST", "/v1/runs"): (200, {"run_id": "run_1", "status": "started"}),
        ("GET", "/v1/runs/run_1"): (200, {"status": "completed", "output": "All done."}),
        ("POST", "/v1/runs/run_1/stop"): (200, {"status": "stopping"}),
        ("GET", "/v1/runs/run_2"): (200, {"status": "failed", "error": "it broke"}),
    }


def _existing() -> dict[tuple[str, str], Answer]:
    answers = _fresh("Found the old chat.")
    answers[("GET", "/api/sessions")] = (200, {"data": [{"id": "s9", "title": " Bot Chat ", "hidden": True}]})
    answers[("POST", "/api/sessions/s9/chat")] = (200, {"message": {"content": "From s9."}})
    return answers


def _mirror() -> dict[tuple[str, str], Answer]:
    """A multiplexed peer: `researcher` is served under /p/researcher; `hermes` is not served."""
    answers = {(m, f"/p/researcher{p}"): a for (m, p), a in _fresh("Researcher here.").items()}
    answers[("GET", "/p/hermes/health")] = (404, {"code": "profile_unknown",
                                                  "error": "Unknown or unconfigured profile"})
    answers[("GET", "/p/old/health")] = (404, {"error": "Unknown or unconfigured profile"})
    return answers


def _older_hermes() -> dict[tuple[str, str], Answer]:
    """An older peer: its 404 for /p/hermes has no code, only the fixed sentence."""
    return {("GET", "/p/hermes/health"): (404, {"error": "Unknown or unconfigured profile"})}


def _queued() -> dict[tuple[str, str], Answer]:
    answers = _fresh()
    answers[("POST", "/api/sessions/s1/chat")] = (200, {"object": "hermes.session.chat.queued", "status": "queued",
                                                        "session_id": "s1", "delivery_id": "dlv_7"})
    return answers


def _broken() -> dict[tuple[str, str], Answer]:
    answers = _fresh()
    answers[("POST", "/api/sessions/s1/chat")] = (500, {"error": {"message": "model unavailable\x1b[31m"}})
    answers[("GET", "/v1/capabilities")] = (404, {"error": {"message": "no route"}})
    answers[("POST", "/v1/runs")] = (200, {"status": "started"})
    answers[("GET", "/v1/runs/run_1")] = (200, "<html>gateway error</html>")
    answers[("POST", "/v1/runs/run_1/stop")] = (200, ["not", "an", "object"])
    return answers


def _hidden_old() -> dict[tuple[str, str], Answer]:
    answers = _fresh()
    answers[("POST", "/api/sessions")] = (400, {"error": {"message": "title 'Bot Chat' already in use"}})
    return answers


def _no_id() -> dict[tuple[str, str], Answer]:
    answers = _fresh()
    answers[("POST", "/api/sessions")] = (200, {"object": "hermes.session", "session": {"title": "Bot Chat"}})
    return answers


SCRIPTS = {"fresh": _fresh, "existing": _existing, "mirror": _mirror, "older-hermes": _older_hermes,
           "queued": _queued, "broken": _broken, "hidden-old": _hidden_old, "no-id": _no_id,
           "silent": lambda: _fresh("[ silent ]"), "closing": lambda: _fresh("Done.\n\n*NO_REPLY*"),
           "prose": lambda: _fresh("NO problem at all")}

AUTHOR = json.dumps({"id": "bot:dixie", "name": "Dixie\x07", "is_bot": "yes", "hops": 2, "origin": "lab"})

CASES: dict[str, tuple[str, list[str]]] = {
    # (script, steps): a step is the arguments after `hermes peer`; `<<text` feeds stdin; `AUTHOR` first sets
    # HERMES_TURN_AUTHOR. The registered peer is `spark` (with its key) at the scripted server.
    "dm": ("fresh", ["dm spark hello", "dm spark hello --json", "dm spark <<from stdin", "dm spark",
                     "dm spark <<", "AUTHOR dm spark hi"]),
    "dm-existing": ("existing", ["dm spark hi", "dm spark/Default hi --json"]),
    "dm-mirror": ("mirror", ["dm spark/researcher hi --json", "dm spark/hermes hi", "dm spark/old hi",
                             "dm spark/Re$earch hi", "dm /x hi", "dm nobody hi"]),
    "dm-older-hermes": ("older-hermes", ["dm spark/hermes hi"]),
    "dm-queued": ("queued", ["dm spark hi", "dm spark hi --json"]),
    "dm-broken": ("broken", ["dm spark hi"]),
    "dm-hidden-old": ("hidden-old", ["dm spark hi"]),
    "dm-no-id": ("no-id", ["dm spark hi"]),
    "dm-silent": ("silent", ["dm spark hi", "dm spark hi --json"]),
    "dm-closing": ("closing", ["dm spark hi", "dm spark hi --json"]),
    "dm-prose": ("prose", ["dm spark hi"]),
    "run": ("fresh", ["run spark 'long task'", "run spark task --idempotency-key ticket-123 --json",
                      "run spark task --idempotency-key ' '", "status spark run_1", "status spark run_1 --json",
                      "status spark run_2", "stop spark run_1", "stop spark run_1 --json", "status spark ' '",
                      "AUTHOR run spark t --idempotency-key k1"]),
    "run-broken": ("broken", ["run spark task", "status spark run_1", "stop spark run_1", "status spark run_9"]),
    "registry": ("fresh", ["", "list", "ls", "add Spark2 --url http://h:1/ --note '  lab box  '",
                           "set spark3 --url https://x.example --key k3", "add 'bad name' --url http://h",
                           "add ok --url ftp://h", "list", "rm spark2", "remove nobody", "ls"]),
}


_GENERATED = re.compile(r"peer-[0-9a-f]{32}")


def _home(root: Path, url: str, *, with_key: bool = True) -> None:
    home = root / "h"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(yaml.safe_dump({"bot_peers": {"spark": {"url": url, "note": "the GPU box"},
                                                                    "keyless": {"url": url}}}))
    if with_key:
        (home / ".env").write_text(f"HERMES_PEER_SPARK_KEY={KEY}\n")


def _registry(root: Path) -> tuple[object, list[str]]:
    config = yaml.safe_load((root / "h" / "config.yaml").read_text()) or {}
    env = root / "h" / ".env"
    keys = sorted(line for line in env.read_text().splitlines() if line.startswith("HERMES_PEER_")) \
        if env.exists() else []
    return config.get("bot_peers"), keys


def _split(step: str) -> tuple[list[str], dict[str, str], str | None]:
    line, marker, stdin = step.partition(" <<") if " <<" in step else (step, "", "")
    environ: dict[str, str] = {}
    if line.startswith("AUTHOR "):
        line, environ["HERMES_TURN_AUTHOR"] = line.removeprefix("AUTHOR "), AUTHOR
    argv = [part.strip("'") for part in re.findall(r"'[^']*'|\S+", line)]
    return argv, environ, stdin if marker else None


def _side(tmp_path: Path, side: str, url: str, script: Script, steps: list[str]) -> tuple[list[Ran], list[object],
                                                                                           object]:
    root = tmp_path / side
    _home(root, url)
    script.seen.clear()
    ran = []
    for step in steps:
        argv, environ, stdin = _split(step)
        done = run(side, ["peer", *argv], root, environ, stdin=stdin)
        ran.append(done._replace(out=_GENERATED.sub("peer-<generated>", done.out)))
    return ran, list(script.seen), _registry(root)


@pytest.mark.parametrize("case", list(CASES))
def test_peer_matches_main(tmp_path: Path, case: str, peer: tuple[str, Script]) -> None:
    url, script = peer
    name, steps = CASES[case]
    script.answers = SCRIPTS[name]()
    old, old_seen, old_registry = _side(tmp_path, "main", url, script, steps)
    new, new_seen, new_registry = _side(tmp_path, "new", url, script, steps)
    for step, theirs, ours in zip(steps, old, new, strict=True):
        assert ours == theirs, f"hermes peer {step}"
    assert new_seen == old_seen
    assert new_registry == old_registry


def test_an_unreachable_or_keyless_peer(tmp_path: Path) -> None:
    """A peer nothing listens on, and a registered peer with no key: both sides refuse the same way."""
    steps = ["dm spark hi", "run spark hi", "status spark run_1", "dm keyless hi", "list"]
    results = []
    for side in ("main", "new"):
        root = tmp_path / side
        _home(root, "http://127.0.0.1:9")
        results.append([run(side, ["peer", *_split(step)[0]], root) for step in steps])
    for step, theirs, ours in zip(steps, *results, strict=True):
        assert ours == theirs, f"hermes peer {step}"


def test_a_redirect_elsewhere_does_not_carry_the_key(tmp_path: Path, peer: tuple[str, Script],
                                                     elsewhere: tuple[str, Script]) -> None:
    """The peer redirects its session listing to another origin: both sides follow it without the bearer key
    (main's open_credentialed_url), and the same-origin chat request still carries it."""
    url, script = peer
    other_url, other = elsewhere
    script.answers = _fresh()
    script.answers[("GET", "/api/sessions")] = (307, {"location": f"{other_url}/api/sessions"})
    other.answers = {("GET", "/api/sessions"): (200, {"data": [{"id": "s1", "title": "Bot Chat"}]})}
    seen = []
    for side in ("main", "new"):
        other.seen.clear()
        ran, at_peer, _ = _side(tmp_path, side, url, script, ["dm spark hi"])
        seen.append((ran, at_peer, list(other.seen)))
    assert seen[1] == seen[0]
    (ran,), at_peer, at_other = seen[1]
    assert ran.code == 0 and ran.out == "Disk is 40% full.\n"
    assert [key for _m, _p, key, _b in at_other] == [""]
    assert [key for _m, _p, key, _b in at_peer] == [f"Bearer {KEY}"] * 2
