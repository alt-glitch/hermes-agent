"""The scripted provider with one script per conversation: concurrent children each get their own.

A request that carries tools takes the next step of the queue whose key appears in its first user
message (the empty key is the parent's). Tool-call ids are numbered per queue (`call_<q><n>_<i>`),
so they do not depend on which child's request arrived first. A step's string `$SUBAGENT` becomes
the first subagent id of the newest delegate_task result in the request (to stop or steer it).
"""
from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from tests.e2e import fake_provider


def _first_user(body: dict) -> str:
    for message in body.get("messages") or ():
        if message.get("role") == "user":
            content = message.get("content")
            return content if isinstance(content, str) else str(content)
    return ""


def _fill(step: dict, body: dict) -> dict:
    text = json.dumps(step)
    if "$SUBAGENT" not in text:
        return step
    for message in reversed(body.get("messages") or ()):
        try:
            result = json.loads(message.get("content") or "") if message.get("role") == "tool" else None
        except ValueError:
            continue
        if isinstance(result, dict) and result.get("subagent_ids"):
            return json.loads(text.replace("$SUBAGENT", result["subagent_ids"][0]))
    return step


class Routed(fake_provider.Script):
    def __init__(self, queues: dict[str, list[dict]], log: Path, aux_text: str, measured: bool = False) -> None:
        super().__init__([], log, aux_text, measured)
        self.queues = queues
        self.cursors = dict.fromkeys(queues, 0)

    def next_step(self, body: dict) -> tuple[dict, int]:
        if not body.get("tools"):
            return {"text": self.aux_text}, 0
        first = _first_user(body)
        key = next((k for k in self.queues if k and k in first), "")
        with self.lock:
            position = list(self.queues).index(key) if key in self.queues else 0
            queue = self.queues.get(key, [])
            cursor = self.cursors.get(key, 0)
            self.cursors[key] = cursor + 1
            number = 100 * (position + 1) + cursor + 1
            return (_fill(queue[cursor], body) if cursor < len(queue) else {"text": "done"}), number


def serve(queues: dict[str, list[dict]], log: Path, aux_text: str = "Fake title",
          measured: bool = False) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake_provider.handler_for(Routed(queues, log, aux_text, measured)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
