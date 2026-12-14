"""The gateway's `/api/sessions` on a scale fixture, the rewrite against `main`: time, memory, SQL per request.

    .venv/bin/python scripts/bench/scale/gateway_bench.py <home> <out.json> [--main <main's hermes>]

Each tree's `hermes gateway run` serves the fixture in turn (API_SERVER_KEY/PORT in its environment), traced
(`hook/sitecustomize.py`). Requests: the first page of the list, every page by offset, the longest chat's header,
its newest 50 messages, every older page by `before_cursor`, and the whole transcript (no `limit`: `main`'s
contract returns all of it).
"""

import argparse
import json
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import sqltrace  # noqa: E402
from cli_bench import environment  # noqa: E402
from stop import stop  # noqa: E402

KEY = "bench-key-0123456789abcdef"
PAGES = 40
"""The list's offset pages read (2,000 rows): `main`'s offset grammar re-reads every row before the offset."""


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def get(port: int, path: str) -> tuple[int, dict]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Authorization": f"Bearer {KEY}"})
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, {"error": error.read().decode(errors="replace")[:300]}


def peak_mb(pid: int) -> float:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    return -1.0


def giant(home: Path) -> str:
    import sqlite3

    conn = sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT id FROM sessions WHERE source NOT IN ('subagent', 'cron')"
                            " ORDER BY message_count DESC LIMIT 1").fetchone()[0]
    finally:
        conn.close()


def bench(home: Path, hermes: str, main: bool, scratch: Path) -> dict:
    stop(home)
    trace = Path(tempfile.mkdtemp(prefix="gw-", dir=scratch))
    port = free_port()
    env = environment(home, main, trace) | {"API_SERVER_KEY": KEY, "API_SERVER_PORT": str(port),
                                            "API_SERVER_ENABLED": "true",
                                            "HERMES_GATEWAY_LOCK_DIR": str(scratch / "locks")}
    cwd = "/home/dev/workspaces/_refs/hermes-baseline" if main else str(REPO)
    actions: list[dict] = []
    log = (trace / "gateway.log").open("wb")
    started = time.time()
    proc = subprocess.Popen([hermes, "gateway", "run"], env=env, cwd=cwd, stdout=log, stderr=log)
    sid = giant(home)
    try:
        while True:
            if proc.poll() is not None:
                raise RuntimeError(f"gateway exited {proc.returncode}; see {trace / 'gateway.log'}")
            try:
                if get(port, "/health")[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.1)
        actions.append({"action": "start to /health", "start": started, "end": time.time()})

        def act(name: str, fn):
            start = time.time()
            note = fn()
            actions.append({"action": name, "start": start, "end": time.time(), "note": note,
                            "peak_mb": round(peak_mb(proc.pid), 1)})

        act("GET /api/sessions", lambda: str(len(get(port, "/api/sessions")[1].get("data", ()))) + " rows")

        def every_page() -> str:
            offset, rows, pages = 0, 0, 0
            while pages < PAGES:
                status, body = get(port, f"/api/sessions?limit=50&offset={offset}")
                pages += 1
                rows += len(body.get("data", ()))
                # Until an empty page: `has_more` is false on a page that carries pins (both trees).
                if status != 200 or not body.get("data"):
                    break
                offset += 50
            return f"{pages} pages, {rows} rows"

        act(f"GET /api/sessions pages by offset (first {PAGES})", every_page)
        act("GET /api/sessions/{longest}", lambda: str(get(port, f"/api/sessions/{sid}")[0]))
        newest: dict = {}

        def latest() -> str:
            status, body = get(port, f"/api/sessions/{sid}/messages?order=latest&limit=50")
            newest.update(body)
            return f"status {status}, {len(body.get('data', ()))} rows"

        act("GET messages order=latest limit=50", latest)

        def back() -> str:
            body, pages, rows = newest, 0, len(newest.get("data", ()))
            while (cursor := body.get("pagination", {}).get("next_cursor")) and pages < 1000:
                status, body = get(port, f"/api/sessions/{sid}/messages?order=latest&limit=50&before_cursor={cursor}")
                pages += 1
                rows += len(body.get("data", ()))
                if status != 200:
                    return f"status {status} after {pages} pages"
            return f"{pages} older pages, {rows} rows"

        act("GET messages every older page by before_cursor", back)
        act("GET messages (no limit: the whole transcript)",
            lambda: f"{len(get(port, f'/api/sessions/{sid}/messages')[1].get('data', ()))} rows")
    finally:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        stop(home)
    for a in actions:
        a["ms"] = round((a["end"] - a["start"]) * 1000, 1)
    attributed = sqltrace.attribute(actions, trace, home / "state.db")
    for a in attributed:
        print(f"{'main' if main else 'new '} {a['ms']:>9.1f} ms {a.get('peak_mb', ''):>7} MB {a['queries']:>6} q "
              f"{a['sql_ms']:>9.1f} ms sql  {a['action']}  {a.get('note') or ''}"
              f"{'  FULL SCAN' if a['full_scans'] else ''}", flush=True)
    return {"tree": "main" if main else "new", "actions": attributed}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("home", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--new", default=str(REPO / ".venv" / "bin" / "hermes"),
                        help="the rewrite's hermes (default: this tree's)")
    parser.add_argument("--main")
    args = parser.parse_args()
    scratch = Path(tempfile.mkdtemp(prefix="gw-bench-", dir=args.out.parent))
    report = {"surface": "gateway", "home": str(args.home),
              "new": bench(args.home, args.new, False, scratch)}
    if args.main:
        report["main"] = bench(args.home, args.main, True, scratch)
    args.out.write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
