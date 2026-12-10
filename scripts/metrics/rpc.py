#!/usr/bin/env python3
"""Time the RPC server against `main`'s, alternating sides, from process start.

    scripts/metrics/rpc.py --main '/path/b.sh /path/main-venv/bin/python' \
                           --new '/path/rpc.sh /path/.venv/bin/python' --runs 5 [--sessions 2000]

Cases, each sample a fresh process on a fresh copy of the same home:
- first-reply: start the stdio server, create a session, send "hello"; the model is
  `tests/e2e/fake_provider.py` answering "done". Times: first reply text, reply complete.
- list-resume: the same server over a `state.db` holding N sessions of 20 messages; times from
  start to the first page of 50 sessions, then the list call alone, then resuming one session
  (main: `session.resume`; new: `sessions.messages` + `session.follow`).

`main`'s stdio server is its dev-harness entry (`python -m tui_gateway.entry`); its product
path adds a daemon and a WebSocket in front, so the comparison favors `main`.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shlex
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]


class Proc:
    def __init__(self, argv: list[str], home: Path, side: str) -> None:
        env = dict(os.environ, BENCH_HOME=str(home), BENCH_CWD=str(home), HERMES_HOME=str(home))
        self.start = time.perf_counter()
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env=env, cwd=home)
        self.side, self.next = side, 0

    def send(self, method: str, params: dict[str, Any]) -> int:
        self.next += 1
        assert self.p.stdin is not None
        self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.next, "method": method, "params": params})
                            + "\n").encode())
        self.p.stdin.flush()
        return self.next

    def read(self) -> dict[str, Any]:
        assert self.p.stdout is not None
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError(f"{self.side}: server exited")
        return json.loads(line)

    def reply(self, ident: int) -> dict[str, Any]:
        while True:
            message = self.read()
            if message.get("id") == ident:
                if "error" in message:
                    raise RuntimeError(f"{self.side}: {message['error']}")
                return message["result"]

    def elapsed(self) -> float:
        return time.perf_counter() - self.start

    def close(self) -> None:
        if self.p.stdin:
            self.p.stdin.close()
        try:
            self.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.p.kill()


def kind(side: str, message: dict[str, Any]) -> str:
    params = message.get("params") or {}
    return params.get("type", "") if side == "main" else (params.get("event") or {}).get("kind", "")


def first_reply(prefix: list[str], side: str, home: Path) -> tuple[float, float]:
    argv = prefix + (["-m", "tui_gateway.entry"] if side == "main" else ["-m", "hermes.rpc", "--stdio"])
    proc = Proc(argv, home, side)
    try:
        if side == "main":
            sid = proc.reply(proc.send("session.create", {}))["session_id"]
            proc.send("prompt.submit", {"session_id": sid, "text": "hello"})
            text_kind, done_kind = "message.delta", "message.complete"
        else:
            proc.reply(proc.send("hello", {"protocol": 1, "client": "bench"}))
            proc.send("session.follow", {"session": "bench-1"})
            proc.send("turn.send", {"session": "bench-1", "request": "r1", "text": "hello", "create": {}})
            text_kind, done_kind = "text.delta", "turn.finished"
        first = None
        while True:
            message = proc.read()
            seen = kind(side, message)
            if seen == text_kind and first is None:
                first = proc.elapsed()
            if seen == done_kind:
                return first or proc.elapsed(), proc.elapsed()
    finally:
        proc.close()


def list_resume(prefix: list[str], side: str, home: Path, target: str) -> tuple[float, float, float]:
    argv = prefix + (["-m", "tui_gateway.entry"] if side == "main" else ["-m", "hermes.rpc", "--stdio"])
    proc = Proc(argv, home, side)
    try:
        if side == "new":
            proc.reply(proc.send("hello", {"protocol": 1, "client": "bench"}))
        method = "session.list" if side == "main" else "sessions.list"
        listed = proc.reply(proc.send(method, {"limit": 50}))
        cold = proc.elapsed()
        assert len(listed["sessions"]) >= 50, listed
        started = time.perf_counter()
        proc.reply(proc.send(method, {"limit": 50}))
        warm = time.perf_counter() - started
        started = time.perf_counter()
        if side == "main":
            resumed = proc.reply(proc.send("session.resume", {"session_id": target}))
            assert resumed.get("messages") or resumed.get("message_count"), str(resumed)[:200]
        else:
            page = proc.reply(proc.send("sessions.messages", {"session": target, "limit": 200}))
            assert len(page["messages"]) == 20
            proc.reply(proc.send("session.follow", {"session": target}))
        return cold, warm, time.perf_counter() - started
    finally:
        proc.close()


def seed(home: Path, count: int, python: Path) -> str:
    """A state.db of *count* sessions x 20 messages, written by the rewrite's store (schema v36,
    which both sides open)."""
    script = (
        "import sys; from pathlib import Path\n"
        "from hermes.store.records import MessageRecord, SessionRecord\n"
        "from hermes.store.sessions import SessionStore, open_state\n"
        "store = SessionStore(open_state(Path(sys.argv[1])))\n"
        "words = 'deploy cluster python sqlite agent model cache tool shell index'.split()\n"
        "for i in range(int(sys.argv[2])):\n"
        "    t = 1.7e9 + i * 60\n"
        "    rec = SessionRecord(id=f'20261201_{i:06d}_aa', source='cli', model='fake-model', started_at=t, cwd='/',"
        " profile_name='default', user_id=None, system_prompt='You are Hermes.', tool_surface='[]',"
        " billing_provider='custom', billing_base_url='http://127.0.0.1:1/v1')\n"
        "    store.create(rec, MessageRecord(role='user', content=f'question {i} ' + ' '.join(words), timestamp=t))\n"
        "    for j in range(19):\n"
        "        role = 'assistant' if j % 2 == 0 else 'user'\n"
        "        store.append(rec.id, MessageRecord(role=role, content=f'{role} {j} ' + ' '.join(words[j % 7:]),"
        " timestamp=t + j + 1))\n"
    )
    subprocess.run([str(python), "-c", script, str(home), str(count)], check=True, cwd=REPO)
    return f"20261201_{count // 2:06d}_aa"


def stats(values: list[float]) -> str:
    ms = [v * 1000 for v in values]
    return f"median {statistics.median(ms):8.1f} ms  range {min(ms):7.1f}-{max(ms):7.1f}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--sessions", type=int, default=2000)
    ap.add_argument("--work", default="/home/dev/workspaces/_refs/tmp/rpc/bench/run")
    ap.add_argument("--only", default="first-reply,list-resume")
    ns = ap.parse_args()
    sides = {"main": shlex.split(ns.main), "new": shlex.split(ns.new)}
    work = Path(ns.work)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    spec = importlib.util.spec_from_file_location("fake_provider", REPO / "tests" / "e2e" / "fake_provider.py")
    assert spec and spec.loader
    provider = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(provider)
    server = provider.serve([], work / "requests.jsonl")
    config = (f"model:\n  provider: custom\n  default: fake-model\n"
              f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
    template = work / "template"
    template.mkdir()
    (template / "config.yaml").write_text(config)
    (template / ".env").write_text("OPENAI_API_KEY=sk-fake\n")
    print(f"load {os.getloadavg()[0]:.2f} on {os.cpu_count()} cpus, {ns.runs} runs per side, alternating")
    counter = 0

    def fresh(source: Path) -> Path:
        nonlocal counter
        counter += 1
        home = work / f"home-{counter}"
        shutil.copytree(source, home)
        return home

    if "first-reply" in ns.only:
        results: dict[str, list[tuple[float, float]]] = {"main": [], "new": []}
        for side, prefix in sides.items():
            first_reply(prefix, side, fresh(template))  # warm-up: page cache, pyc
        for _ in range(ns.runs):
            for side, prefix in sides.items():
                results[side].append(first_reply(prefix, side, fresh(template)))
        for side, samples in results.items():
            print(f"first-reply  {side:4}  text   {stats([s[0] for s in samples])}")
            print(f"first-reply  {side:4}  done   {stats([s[1] for s in samples])}")
    if "list-resume" in ns.only:
        stocked = work / "stocked"
        shutil.copytree(template, stocked)
        target = seed(stocked, ns.sessions, Path(sys.executable if not ns.new else shlex.split(ns.new)[-1]))
        lists: dict[str, list[tuple[float, float, float]]] = {"main": [], "new": []}
        for side, prefix in sides.items():
            list_resume(prefix, side, fresh(stocked), target)
        for _ in range(ns.runs):
            for side, prefix in sides.items():
                lists[side].append(list_resume(prefix, side, fresh(stocked), target))
        for side, samples in lists.items():
            print(f"list-resume  {side:4}  start-to-list  {stats([s[0] for s in samples])}")
            print(f"list-resume  {side:4}  list call      {stats([s[1] for s in samples])}")
            print(f"list-resume  {side:4}  resume         {stats([s[2] for s in samples])}")
    server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
