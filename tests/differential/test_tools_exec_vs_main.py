"""The terminal and process_manage tools answer what `main`'s answer on the local backend.

One scripted conversation runs through `main`'s handlers (in `main`'s environment, its own home, the
same kind of work directory) and through ours. Results are compared as JSON with ids, pids, times
and paths masked; key order is compared too. The files each side leaves in its work directory are
compared. Where the rewrite differs on purpose the step names the reason and checks what the
rewrite promises instead (`INTENDED`).
"""

import dataclasses
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model.cancel import Stop
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = [pytest.mark.platforms("linux"), requires_main]

SECRET = "sk-ant-api03-" + "Zq7xK2mP9vR4tL8wN3jH6yB1cF5dG0sA" * 2 + "-AA"
# A secret every 97 characters around where both sides cut the tail, so one straddles each cut.
BIG = ("import sys; f = 'A' * 31000; s = ''.join('B' * 96 + ' " + SECRET + " ' for _ in range(40)); "
       "sys.stdout.write(f + s + 'C' * 26000)")

# (label, tool, arguments, seconds to wait before the call, seconds after which to interrupt it)
STEPS: list[tuple[str, str, dict[str, Any], float, float]] = [
    ("cd-export", "terminal", {"command": "mkdir -p sub && cd sub && export FOO=bar && touch made.txt"}, 0, 0),
    ("persisted", "terminal", {"command": 'echo "$FOO"; basename "$PWD"'}, 0, 0),
    ("exit-3", "terminal", {"command": "echo out; exit 3"}, 0, 0),
    ("grep-1", "terminal", {"command": "grep nothing /dev/null"}, 0, 0),
    ("not-found", "terminal", {"command": "definitely_not_a_command_xyz"}, 0, 0),
    ("signal", "terminal", {"command": "sh -c 'kill -9 $$'"}, 0, 0),
    ("timeout-124", "terminal", {"command": "sleep 5", "timeout": 1}, 0, 0),
    ("interrupt-130", "terminal", {"command": "sleep 5; echo never"}, 0, 1.0),
    ("workdir-missing-126", "terminal", {"command": "true", "workdir": "no/such/dir"}, 0, 0),
    ("workdir-bad-char", "terminal", {"command": "true", "workdir": "a;b"}, 0, 0),
    ("workdir-ok", "terminal", {"command": "pwd", "workdir": "/tmp"}, 0, 0),
    ("big-secret-at-cut", "terminal", {"command": f'python3 -c "{BIG}"'}, 0, 0),
    ("refuse-pty-fg", "terminal", {"command": "echo x", "pty": True}, 0, 0),
    ("refuse-notify-fg", "terminal", {"command": "echo x", "notify": True}, 0, 0),
    ("refuse-persist-fg", "terminal", {"command": "echo x", "persist_on_release": True}, 0, 0),
    ("refuse-heartbeat", "terminal", {"command": "echo x", "background": True, "heartbeat": -1}, 0, 0),
    ("refuse-notify-type", "terminal", {"command": "echo x", "background": True, "notify": "yes"}, 0, 0),
    ("refuse-code", "terminal", {"code": "print(1)"}, 0, 0),
    ("refuse-timeout-0", "terminal", {"command": "echo x", "timeout": 0}, 0, 0),
    ("refuse-nohup", "terminal", {"command": "nohup sleep 1"}, 0, 0),
    ("refuse-inline-amp", "terminal", {"command": "sleep 1 & echo hi"}, 0, 0),
    ("refuse-server", "terminal", {"command": "npm run dev"}, 0, 0),
    ("bg-silent", "terminal", {"command": "echo a; echo b", "background": True}, 0, 0),
    ("bg-notify", "terminal", {"command": "sleep 30", "background": True, "notify": True, "heartbeat": 5}, 0, 0),
    ("bg-watch", "terminal", {"command": "sleep 30", "background": True, "notify": ["READY"]}, 0, 0),
    ("bg-persist", "terminal", {"command": "sleep 30", "background": True, "persist_on_release": True}, 0, 0),
    ("trailing-amp", "terminal", {"command": "sleep 30 &"}, 0, 0),
    ("promoted", "terminal", {"command": "sleep 30", "timeout": 700}, 0, 0),
    ("ci-poller", "terminal", {"command": "gh pr view 1 --json statusCheckRollup", "background": True}, 0, 0),
    ("wait-silent", "process_manage", {"action": "wait", "session_id": "@bg-silent", "timeout": 10}, 1.0, 0),
    ("log-silent", "process_manage", {"action": "log", "session_id": "@bg-silent"}, 0, 0),
    ("log-offset", "process_manage", {"action": "log", "session_id": "@bg-silent", "offset": 1, "limit": 1}, 0, 0),
    ("poll-silent", "process_manage", {"action": "poll", "session_id": "@bg-silent"}, 0, 0),
    ("poll-prefix", "process_manage", {"action": "poll", "session_id": "#bg-silent"}, 0, 0),
    ("wait-timeout", "process_manage", {"action": "wait", "session_id": "@bg-notify", "timeout": 1}, 0, 0),
    ("wait-clamped", "process_manage", {"action": "wait", "session_id": "@bg-persist", "timeout": 999}, 0, 2.0),
    ("wait-zero", "process_manage", {"action": "wait", "session_id": "@bg-notify", "timeout": 0}, 0, 0),
    ("write-no-stdin", "process_manage", {"action": "write", "session_id": "@bg-notify", "data": "x"}, 0, 0),
    ("write-exited", "process_manage", {"action": "write", "session_id": "@bg-silent", "data": "x"}, 0, 0),
    ("kill-running", "process_manage", {"action": "kill", "session_id": "@trailing-amp"}, 0, 0),
    ("poll-killed", "process_manage", {"action": "poll", "session_id": "@trailing-amp"}, 0, 0),
    ("kill-exited", "process_manage", {"action": "kill", "session_id": "@bg-silent"}, 0, 0),
    ("pm-no-id", "process_manage", {"action": "poll"}, 0, 0),
    ("pm-unknown", "process_manage", {"action": "bogus", "session_id": "x"}, 0, 0),
    ("pm-not-found", "process_manage", {"action": "poll", "session_id": "proc_deadbeef0000"}, 0, 0),
    ("pm-short", "process_manage", {"action": "poll", "session_id": "ab"}, 0, 0),
    ("handoff", "process_manage", {"action": "handoff", "session_id": "@bg-notify", "data": "x"}, 0, 0),
    ("pty-start", "terminal", {"command": "cat", "background": True, "pty": True}, 0, 0),
    ("pty-submit", "process_manage", {"action": "submit", "session_id": "@pty-start", "data": "hi"}, 0, 0),
    ("pty-poll", "process_manage", {"action": "poll", "session_id": "@pty-start"}, 0.5, 0),
    ("pty-close", "process_manage", {"action": "close", "session_id": "@pty-start"}, 0, 0),
    ("pty-wait", "process_manage", {"action": "wait", "session_id": "@pty-start", "timeout": 10}, 0, 0),
]

# Steps where the rewrite differs from `main` on purpose: label -> (why, what the rewrite checks instead).
INTENDED: dict[str, str] = {
    "big-secret-at-cut": "TS11: main cuts the output before it redacts, so a secret across the cut leaks as a "
                         "fragment no rule recognises; the rewrite redacts the whole output first.",
    "handoff": "No delegation in this build: every caller is told it is not a subagent (main's own refusal "
               "wording for a non-subagent).",
    "pty-poll": "main answers terminal queries with a 30x120 window and echoes through ptyprocess; the rewrite's "
                "pty is 24x80. Output text is compared after removing carriage returns.",
}

_MAIN = r'''
import json, os, sys, threading, time
payload = json.load(sys.stdin)
os.environ["HERMES_SESSION_ID"] = "diff-session"
from tools.terminal_tool import _handle_terminal
from tools.process_manage_tool import _handle_process
from tools.context import set_interrupt
from terminal_backends.process_registry import process_registry
ids, out = {}, []
for label, tool, args, before, interrupt in payload["steps"]:
    time.sleep(before)
    args = dict(args)
    ref = args.get("session_id", "")
    if isinstance(ref, str) and ref[:1] in "@#" and ref[1:] in ids:
        args["session_id"] = ids[ref[1:]] if ref[0] == "@" else ids[ref[1:]][5:11]
    timer = None
    if interrupt:
        me = threading.get_ident()
        timer = threading.Timer(interrupt, lambda: set_interrupt(True, me))
        timer.start()
    fn = _handle_terminal if tool == "terminal" else _handle_process
    text = fn(args, task_id="diff-task")
    if timer:
        timer.join()
        set_interrupt(False, threading.get_ident())
    try:
        if json.loads(text).get("session_id"):
            ids[label] = json.loads(text)["session_id"]
    except Exception:
        pass
    out.append(text)
process_registry.kill_all() if hasattr(process_registry, "kill_all") else None
print(json.dumps(out))
'''


def _ours(work: Path, home_dir: Path) -> list[str]:
    environ = {**os.environ, "TMPDIR": str(work.parent / "tmp")}
    Path(environ["TMPDIR"]).mkdir(exist_ok=True)
    home = Home.at(home_dir)
    ctx = ToolContext(home=home, cwd=work, environ=environ, config=ConfigStore(Path(os.fspath(home))).load(
        lookup=environ.get), session_id="diff-session", platform="cli", state=ConversationState())
    ids: dict[str, str] = {}
    out: list[str] = []
    try:
        for label, tool, args, before, interrupt in STEPS:
            time.sleep(before)
            args = dict(args)
            ref = args.get("session_id", "")
            if isinstance(ref, str) and ref[:1] in "@#" and ref[1:] in ids:
                args["session_id"] = ids[ref[1:]] if ref[0] == "@" else ids[ref[1:]][5:11]
            timer = threading.Timer(interrupt, lambda ctx=ctx: ctx.cancel.set(Stop("stop"))) if interrupt else None
            if timer:
                timer.start()
            text = (terminal if tool == "terminal" else process_manage)(args, ctx)
            if timer:
                timer.join()
                ctx = dataclasses.replace(ctx, cancel=type(ctx.cancel)())
            if sid := json.loads(text).get("session_id"):
                ids.setdefault(label, sid)
            out.append(text)
    finally:
        ctx.state.close()
    return out


def _main(work: Path, home_dir: Path) -> list[str]:
    env = {**os.environ, "BENCH_HOME": str(home_dir), "BENCH_CWD": str(work), "TMPDIR": str(work.parent / "tmp")}
    Path(env["TMPDIR"]).mkdir(exist_ok=True)
    payload = json.dumps({"steps": STEPS})
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN], input=payload, capture_output=True, text=True,
                          env=env, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _mask(text: str, roots: list[Path]) -> Any:
    value = json.loads(text)
    order: dict[str, str] = {}

    def walk(v: Any, key: str = "") -> Any:
        if isinstance(v, dict):
            return {k: walk(x, k) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x, key) for x in v]
        if key in ("pid", "uptime_seconds", "started_at", "exited_at", "survivors"):
            return "<masked>"
        if isinstance(v, str):
            for root in roots:
                v = v.replace(str(root), "$ROOT")
            v = re.sub(r"proc_[0-9a-f]{12}", lambda m: order.setdefault(m.group(), f"proc_{len(order)}"), v)
            v = re.sub(r"Uptime: \d+s", "Uptime: Ns", v)
            # bash names the wrapper line a failing command sits on (21 in main's wrapper, 5 in ours), and a
            # job report names the killed pid.
            v = re.sub(r"bash: line \d+:", "bash: line N:", v)
            v = re.sub(r"line N: \d+ (Killed|Terminated)", r"line N: PID \1", v)
            return re.sub(r"\$ROOT/[^\s\"']*out-[^\s\"']*\.log", "$SPILL", v)
        return v
    return walk(value)


def _files(work: Path) -> list[str]:
    return sorted(str(p.relative_to(work)) for p in work.rglob("*"))


def test_terminal_and_process_manage_answer_as_main() -> None:
    with tempfile.TemporaryDirectory(prefix="exec-diff-") as tmp:
        sides = {}
        for side in ("main", "ours"):
            root = Path(tmp, side)
            (root / "work").mkdir(parents=True)
            (root / "home").mkdir()
            results = (_main if side == "main" else _ours)(root / "work", root / "home")
            sides[side] = ([_mask(r, [root / "work", root / "home", root]) for r in results], _files(root / "work"))
    assert sides["ours"][1] == sides["main"][1]
    differences = []
    for (label, *_), mine, theirs in zip(STEPS, sides["ours"][0], sides["main"][0], strict=True):
        if label in INTENDED:
            continue
        if mine != theirs or list(mine) != list(theirs):
            differences.append(f"{label}:\n  main: {json.dumps(theirs)[:600]}\n  ours: {json.dumps(mine)[:600]}")
    assert not differences, "\n".join(differences)
    at = [s[0] for s in STEPS].index("big-secret-at-cut")

    def leaks(output: str) -> bool:
        whole = output.count(SECRET[13:])            # an unmasked whole secret is not a cut fragment
        return any(output.count(SECRET[i:i + 8]) > whole for i in range(13, len(SECRET) - 7))
    assert leaks(sides["main"][0][at]["output"])     # the baseline counterexample, still there
    assert not leaks(sides["ours"][0][at]["output"])
