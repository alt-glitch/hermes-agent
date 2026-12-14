"""The terminal UI on a scale fixture, the rewrite against `main`: resume the longest chat and scroll back.

    .venv/bin/python scripts/bench/scale/tui_bench.py <home> <out.json> [--new <hermes>] [--main <main's hermes>]

Each tree's `hermes --tui --resume <longest>` runs in a 160x48 terminal under termctrl (`~/.cargo/bin/termctrl`),
its Python traced (`hook/sitecustomize.py`). Actions: start to the newest reply on screen; 40 Page Up presses, each
waiting for the screen to change; the resident memory of every process of the run after each.
"""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import sqltrace  # noqa: E402
from cli_bench import environment  # noqa: E402
from stop import stop  # noqa: E402

TERMCTRL = str(Path.home() / ".cargo" / "bin" / "termctrl")


def longest(home: Path) -> tuple[str, str]:
    """The longest conversation's tip and two words of its newest reply (what the screen shows first)."""
    conn = sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)
    try:
        sid = conn.execute("SELECT id FROM sessions WHERE source NOT IN ('subagent', 'cron')"
                           " ORDER BY message_count DESC LIMIT 1").fetchone()[0]
        text = conn.execute("SELECT content FROM messages WHERE session_id = ? AND role = 'assistant'"
                            " AND length(content) > 40 ORDER BY id DESC LIMIT 1", (sid,)).fetchone()[0]
        return sid, " ".join(text.split()[:2])
    finally:
        conn.close()


def screen(name: str) -> str:
    return subprocess.run([TERMCTRL, "show", name], capture_output=True, text=True, check=False).stdout


def rss_mb(root: int) -> float:
    """Resident memory of *root* and every descendant."""
    total, todo = 0, [root]
    while todo:
        pid = todo.pop()
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
            todo += [int(c) for c in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]
        except OSError:
            continue
    return round(total / 1024, 1)


CONFIG = ("model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:9/v1\n"
          "gateway:\n  multiplex_profiles: true\n"
          "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n")
"""A model nothing is sent to, the consent prompt answered (no), the gateway flag the host would write itself."""


def bench(home: Path, hermes: str, main: bool, scratch: Path) -> dict:
    stop(home)
    (home / "config.yaml").write_text(CONFIG, encoding="utf-8")
    sid, needle = longest(home)
    trace = Path(tempfile.mkdtemp(prefix="tui-", dir=scratch))
    env = environment(home, main, trace)
    name = f"scale-tui-{'main' if main else 'new'}-{os.getpid()}"
    cwd = "/home/dev/workspaces/_refs/hermes-baseline" if main else str(REPO)
    command = ["env", "-i", *[f"{k}={v}" for k, v in env.items()], hermes, "--tui", "--resume", sid]
    actions: list[dict] = []
    start = time.time()
    subprocess.run([TERMCTRL, "start", "--cols", "160", "--rows", "48", "--cwd", cwd, name, "--", *command],
                   check=True, capture_output=True)
    try:
        found = subprocess.run([TERMCTRL, "wait", "--timeout", "180000", name, needle], capture_output=True,
                               text=True, check=False).returncode == 0
        pid = _pid_of(name)
        actions.append({"action": "start to the newest reply on screen", "start": start, "end": time.time(),
                        "note": "shown" if found else f"NOT SHOWN: {needle!r}", "rss_mb": rss_mb(pid) if pid else -1})
        begin = time.time()
        changed = 0
        for _ in range(40):
            before = screen(name)
            if subprocess.run([TERMCTRL, "send", name, "page-up"], check=False, capture_output=True).returncode:
                break  # the UI is gone
            deadline = time.time() + 10
            while time.time() < deadline:
                if screen(name) != before:
                    changed += 1
                    break
        actions.append({"action": "40 Page Up presses (each until the screen moves)", "start": begin,
                        "end": time.time(), "note": f"{changed} moved", "rss_mb": rss_mb(pid) if pid else -1})
    finally:
        subprocess.run([TERMCTRL, "stop", name], check=False, capture_output=True)
        stop(home)
    for a in actions:
        a["ms"] = round((a["end"] - a["start"]) * 1000, 1)
    attributed = sqltrace.attribute(actions, trace, home / "state.db")
    for a in attributed:
        print(f"{'main' if main else 'new '} {a['ms']:>9.1f} ms {a['rss_mb']:>7} MB {a['queries']:>6} q "
              f"{a['sql_ms']:>9.1f} ms sql  {a['action']}  {a.get('note') or ''}", flush=True)
    return {"tree": "main" if main else "new", "actions": attributed}


def _pid_of(name: str) -> int | None:
    """The run's process: the newest `env -i ... --tui` child whose command line holds the session name's run."""
    found = subprocess.run(["pgrep", "-n", "-f", "--", "--tui --resume"], capture_output=True, text=True, check=False)
    return int(found.stdout.split()[0]) if found.stdout.strip() else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("home", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--new", default=str(REPO / ".venv" / "bin" / "hermes"))
    parser.add_argument("--main")
    args = parser.parse_args()
    scratch = Path(tempfile.mkdtemp(prefix="tui-bench-", dir=args.out.parent))
    report = {"surface": "tui", "home": str(args.home), "new": bench(args.home, args.new, False, scratch)}
    if args.main:
        report["main"] = bench(args.home, args.main, True, scratch)
    args.out.write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
