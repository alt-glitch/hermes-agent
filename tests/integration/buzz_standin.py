"""A stand-in Buzz community: a Nostr relay (WebSocket, NIP-42) and the `buzz` CLI, sharing one folder.

The relay serves `ws://127.0.0.1:<port>`: it sends `["AUTH", challenge]`, checks the answer (kind
22242, the `relay` and `challenge` tags, the event id as NIP-01 defines it, the expected pubkey and
its BIP-340 signature) and answers `["OK", id, true|false, msg]`; then serves `REQ` filters (`kinds`,
`#h`, `#p`, `since`, `limit`) with stored events, `EOSE`, and every event stored later. Events live in
`<dir>/events/<channel>.jsonl`; whatever is appended there (by a test, or by the CLI publishing) is
streamed to matching subscriptions.

The CLI (`cli` below, run as `python buzz_standin.py cli <args>` through a wrapper the test makes)
answers the commands `main`'s adapter used with the JSON shapes it parsed: `users get [--pubkey]`,
`channels list`, `channels members`, `dms list`, `messages get`, `messages send` (content on stdin,
`--reply-to`, `--mention`, `--file`; publishes the event), `messages edit`, `messages delete`,
`reactions add`, `media get -o`. Every call is logged to `<dir>/calls.jsonl`.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Any

ME_KEY = "00" * 31 + "07"
ALICE, BOB = "a1" * 32, "b0" * 32
TOWN, DMID = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


def event(channel: str, content: str, *, pubkey: str = ALICE, tags: list[list[str]] | None = None,
          event_id: str | None = None, at: int | None = None, kind: int = 9) -> dict[str, Any]:
    return {"id": event_id or secrets.token_hex(32), "pubkey": pubkey, "created_at": at or int(time.time()),
            "kind": kind, "content": content, "tags": [["h", channel], *(tags or [])], "sig": "00" * 64}


def append(folder: Path, channel: str, item: dict[str, Any]) -> None:
    (folder / "events").mkdir(exist_ok=True)
    with (folder / "events" / f"{channel}.jsonl").open("a") as out:
        out.write(json.dumps(item) + "\n")


def stored(folder: Path) -> list[dict[str, Any]]:
    found = []
    for path in sorted((folder / "events").glob("*.jsonl")) if (folder / "events").exists() else []:
        found += [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return found


def matches(item: dict[str, Any], wanted: dict[str, Any]) -> bool:
    tags = item.get("tags") or []
    if "kinds" in wanted and item.get("kind") not in wanted["kinds"]:
        return False
    for key in ("#h", "#p"):
        if key in wanted and not any(t[0] == key[1] and t[1] in wanted[key] for t in tags if len(t) > 1):
            return False
    return item.get("created_at", 0) >= wanted.get("since", 0)


class Relay:
    def __init__(self, folder: Path, pubkey: str, *, accept: bool = True) -> None:
        from websockets.sync.server import serve

        self.folder, self.pubkey, self.accept = folder, pubkey, accept
        self.lock = threading.Lock()
        self.conns: list[Any] = []
        self.auths: list[dict[str, Any]] = []
        self.server = serve(self._serve, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.socket.getsockname()[1]}"

    def close(self) -> None:
        self.drop()
        self.server.shutdown()

    def drop(self) -> None:
        with self.lock:
            conns, self.conns = list(self.conns), []
        for conn in conns:
            conn.close()

    def authenticated(self) -> int:
        with self.lock:
            return len(self.conns)

    def _serve(self, conn: Any) -> None:
        challenge = secrets.token_hex(8)
        conn.send(json.dumps(["AUTH", challenge]))
        try:
            _kind, answer = json.loads(conn.recv(timeout=30))
        except Exception:
            return
        ok, why = self._check(answer, challenge)
        conn.send(json.dumps(["OK", answer.get("id"), ok, why]))
        if not ok:
            conn.close()
            return
        subscriptions: dict[str, dict[str, Any]] = {}
        sent: set[str] = set()
        with self.lock:
            self.conns.append(conn)
        threading.Thread(target=self._stream, args=(conn, subscriptions, sent), daemon=True).start()
        try:
            for raw in conn:
                frame = json.loads(raw)
                if frame[0] == "REQ":
                    wanted = dict(frame[2])
                    with self.lock:
                        subscriptions[frame[1]] = wanted
                    hits = [e for e in stored(self.folder) if matches(e, wanted)]
                    for item in hits[-wanted["limit"]:] if "limit" in wanted else hits:
                        conn.send(json.dumps(["EVENT", frame[1], item]))
                        sent.add(f"{frame[1]}/{item['id']}")
                    conn.send(json.dumps(["EOSE", frame[1]]))
        except Exception:
            pass
        finally:
            with self.lock:
                if conn in self.conns:
                    self.conns.remove(conn)

    def _check(self, answer: dict[str, Any], challenge: str) -> tuple[bool, str]:
        from hermes.gateway.platforms.buzz._nostr import verify

        tags = answer.get("tags") or []
        body = json.dumps([0, answer.get("pubkey"), answer.get("created_at"), answer.get("kind"), tags, ""],
                          separators=(",", ":"), ensure_ascii=False).encode()
        digest = hashlib.sha256(body).digest()
        good = (answer.get("kind") == 22242 and ["challenge", challenge] in tags
                and any(t[0] == "relay" and t[1].startswith("ws://127.0.0.1:") for t in tags)
                and answer.get("id") == digest.hex() and answer.get("pubkey") == self.pubkey
                and verify(digest, self.pubkey, bytes.fromhex(answer.get("sig", ""))))
        self.auths.append(answer)
        if not self.accept:
            return False, "auth-required: not a member of this community"
        return (True, "") if good else (False, "invalid: bad auth event")

    def _stream(self, conn: Any, subscriptions: dict[str, dict[str, Any]], sent: set[str]) -> None:
        while True:
            time.sleep(0.1)
            with self.lock:
                if conn not in self.conns:
                    return
                current = dict(subscriptions)
            for item in stored(self.folder):
                for sub, wanted in current.items():
                    if f"{sub}/{item['id']}" not in sent and matches(item, wanted):
                        sent.add(f"{sub}/{item['id']}")
                        try:
                            conn.send(json.dumps(["EVENT", sub, item]))
                        except Exception:
                            return


# --- the CLI -------------------------------------------------------------------------------------

def cli(argv: list[str]) -> int:
    folder = Path(os.environ["BUZZ_STANDIN_DIR"])
    state = json.loads((folder / "state.json").read_text())
    content = sys.stdin.read() if "--content" in argv and argv[argv.index("--content") + 1] == "-" else None
    with (folder / "calls.jsonl").open("a") as out:
        out.write(json.dumps({"argv": argv, "stdin": content, "key": os.environ.get("BUZZ_PRIVATE_KEY"),
                              "relay": os.environ.get("BUZZ_RELAY_URL"),
                              "leaked": sorted(k for k in os.environ if k.endswith("_API_KEY"))}) + "\n")

    def option(name: str) -> str | None:
        return argv[argv.index(name) + 1] if name in argv else None

    me = state["me"]
    command = " ".join(argv[:2])
    if command == "users get":
        pubkey = option("--pubkey")
        if pubkey is None:
            print(json.dumps([me]))
        else:
            print(json.dumps([{"pubkey": pubkey, "display_name": state["people"].get(pubkey, "")}]))
    elif command == "channels list":
        print(json.dumps(state["channels"]))
    elif command == "dms list":
        print(json.dumps(state["dms"]))
    elif command == "channels members":
        print(json.dumps([{"pubkey": p} for p in [me["pubkey"], *state["people"]]]))
    elif command == "messages get":
        channel, since = option("--channel"), int(option("--since") or 0)
        found = [e for e in stored(folder) if ["h", channel] in e["tags"] and e["created_at"] >= since]
        print(json.dumps(list(reversed(found))[: int(option("--limit") or 50)]))
    elif command == "messages send":
        refusal = folder / "refuse.json"
        if refusal.exists():
            spec = json.loads(refusal.read_text())
            refusal.unlink()
            print(json.dumps(spec["stderr"]), file=sys.stderr)
            return int(spec["code"])
        tags = [["e", option("--reply-to") or "", "", "reply"]] if option("--reply-to") else []
        tags += [["p", argv[i + 1]] for i, a in enumerate(argv) if a == "--mention"]
        item = event(str(option("--channel")), content or "", pubkey=me["pubkey"], tags=tags)
        if option("--file"):
            item["tags"].append(["imeta", f"url {option('--file')}"])
        append(folder, str(option("--channel")), item)
        print(json.dumps({"accepted": True, "event_id": item["id"]}))
    elif command in ("messages edit", "messages delete", "reactions add"):
        print(json.dumps({"accepted": True, "event_id": secrets.token_hex(32)}))
    elif command == "media get":
        target, url = argv[argv.index("-o") + 1], argv[-1]
        Path(target).write_bytes(bytes.fromhex(state["media"][url]))
        print(json.dumps({"path": target}))
    else:
        print(json.dumps({"error": "usage", "message": f"unknown command {command}"}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__" and sys.argv[1:2] == ["cli"]:
    sys.exit(cli(sys.argv[2:]))
