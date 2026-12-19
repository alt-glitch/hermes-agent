"""Drive the RPC server (what the desktop and the terminal UI talk to) on a scale fixture, the way the
desktop does, and time each action with the SQL it ran.

    .venv/bin/python scripts/bench/scale/rpc_bench.py <home> <out.json>

The server runs as its own process (`python -m hermes.rpc --stdio`) with every statement traced
(`hook/sitecustomize.py`). Actions run one after another; each one's statements are those started in
its wall-clock window. Per action: wall time, statements, their time, the most repeated statement and
the full scans (`sqltrace.summarise`), the server's resident memory after it.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sqltrace  # noqa: E402
from stop import stop  # noqa: E402


class Server:
    def __init__(self, home: Path, trace: Path, python: str = sys.executable) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env |= {"HERMES_HOME": str(home), "HERMES_SQLTRACE": str(trace), "PYTHONPATH": str(HERE / "hook"),
                "HERMES_NO_UPDATE_CHECK": "1"}
        self.began = time.time()
        self.err = (trace / "stderr.log").open("wb")
        self.proc = subprocess.Popen([python, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self.err, env=env)
        self.next = 0
        self.received = 0   # bytes of the replies read so far
        self.early: dict[int, tuple[dict, int]] = {}   # replies read while waiting for another, by id

    def send(self, method: str, params: dict) -> int:
        self.next += 1
        assert self.proc.stdin
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.next, "method": method,
                                          "params": params}).encode() + b"\n")
        self.proc.stdin.flush()
        return self.next

    def reply(self, ident: int, method: str) -> dict:
        assert self.proc.stdout
        while ident not in self.early:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(f"server closed during {method}")
            frame = json.loads(line)
            if isinstance(frame.get("id"), int):
                self.early[frame["id"]] = (frame, len(line))
        frame, size = self.early.pop(ident)
        self.received += size
        if "error" in frame:
            raise RuntimeError(f"{method}: {frame['error']}")
        return frame["result"]

    def call(self, method: str, params: dict) -> dict:
        return self.reply(self.send(method, params), method)

    def rss_mb(self) -> float:
        for line in Path(f"/proc/{self.proc.pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
        return 0.0

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.err.close()


def run(home: Path, out: Path, python: str = sys.executable) -> dict:
    trace = Path(tempfile.mkdtemp(prefix="rpc-trace-", dir=out.parent))
    actions: list[dict] = []
    stop(home)
    server = Server(home, trace, python)

    def act(name: str, fn):
        start, mono, received = time.time(), time.monotonic(), server.received
        value = fn()
        actions.append({"action": name, "start": start, "end": time.time(), "mono": (mono, time.monotonic()),
                        "bytes": server.received - received, "rss_mb": round(server.rss_mb(), 1)})
        return value

    try:
        act("cold start (hello)", lambda: server.call("hello", {"protocol": 1, "client": "desktop"}))
        first = act("sidebar first page (sessions.list)", lambda: server.call("sessions.list", {"profile": "default"}))

        def all_pages():
            page, n = first, len(first["sessions"])
            while page["next"]:
                page = server.call("sessions.list", {"profile": "default", "before": page["next"]})
                n += len(page["sessions"])
            return n

        listed = act("sidebar scroll through all (sessions.list pages)", all_pages)
        typed = ""
        for ch in "zq12":
            typed += ch
            act(f"search typing {typed!r} (sessions.query)", lambda t=typed: server.call("sessions.query", {
                "profile": "default", "text": t, "sort": "discovery", "limit": 50,
                "filters": [{"kind": "archived", "value": False}]}))
        common = " ".join(first["sessions"][0]["title"].split()[:1]) if first["sessions"][0]["title"] else "the"
        act("search a common word (sessions.query)", lambda: server.call("sessions.query", {
            "profile": "default", "text": common.lower(), "sort": "discovery", "limit": 50,
            "filters": [{"kind": "archived", "value": False}]}))
        act("message search (sessions.search)", lambda: server.call("sessions.search", {"query": common.lower()}))
        giant = max(first["sessions"], key=lambda s: s["message_count"])
        act("open longest chat header (sessions.get)", lambda: server.call("sessions.get", {"session": giant["id"]}))

        meter: list[int] = []

        def as_the_desktop() -> dict:
            """The desktop asks the context meter and the newest page together on opening a chat: the action ends
            when the page is answered (a page that waits behind the meter's read shows here)."""
            meter.append(server.send("session.context_breakdown", {"session": giant["id"]}))
            return server.reply(server.send("sessions.messages", {"session": giant["id"], "limit": 50}),
                                "sessions.messages")

        act("open longest chat as the desktop does (context meter + newest page together)", as_the_desktop)
        server.reply(meter[0], "session.context_breakdown")   # outside every action: the next starts after it
        newest = act("open longest chat newest page (sessions.messages 50)",
                     lambda: server.call("sessions.messages", {"session": giant["id"], "limit": 50}))

        def back():
            page, n = newest, len(newest["messages"])
            while page["more"] and page["messages"]:
                page = server.call("sessions.messages", {"session": giant["id"],
                                                         "before": page["messages"][0]["id"], "limit": 50})
                n += len(page["messages"])
            return n

        scrolled = act("scroll back through longest chat (sessions.messages pages)", back)
        for row in first["sessions"][:20]:
            act("click a chat (get + newest page)", lambda r=row: (
                server.call("sessions.get", {"session": r["id"]}),
                server.call("sessions.messages", {"session": r["id"], "limit": 50})))
    finally:
        server.close()
        stop(home)

    events = [e for f in trace.glob("*.jsonl") for e in sqltrace.load(f)]
    db = home / "state.db"
    results = []
    for a in actions:
        # By the monotonic clock: the host's wall clock can step back mid-run (it did by ~0.9 s) and move statements
        # between actions.
        mine = [e for e in events if a["mono"][0] <= e.get("mono", e["t"]) <= a["mono"][1]]
        results.append({"action": a["action"], "ms": round((a["mono"][1] - a["mono"][0]) * 1000, 1),
                        "bytes": a["bytes"], "rss_mb": a["rss_mb"], **sqltrace.summarise(mine, db)})
    report = {"surface": "rpc", "home": str(home), "listed": listed, "scrolled_messages": scrolled,
              "giant": giant["id"], "giant_messages": giant["message_count"], "actions": results}
    out.write_text(json.dumps(report, indent=1))
    return report


if __name__ == "__main__":
    # [python]: another tree's interpreter (its venv), to measure that tree on the same fixture.
    report = run(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:4])
    for r in report["actions"]:
        print(f"{r['ms']:>9.1f} ms {r['queries']:>6} q {r.get('ms_sql', '')} {r['rss_mb']:>7} MB  {r['action']}"
              f"{'  FULL SCAN' if r['full_scans'] else ''}{'  N+1?' if r['repeated'] else ''}")
