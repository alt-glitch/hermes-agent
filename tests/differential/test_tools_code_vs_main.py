"""execute_code answers what `main`'s answers on the local backend, call for call.

One conversation's calls run through `main`'s handler (in `main`'s environment, its own home and work
directory) and through ours, with the same `code_execution.*` config. Results are compared as JSON
(keys and order too) with durations, paths and the kernel runner's own traceback frames masked; the
files each side leaves in its work directory are compared. Steps where the rewrite differs on
purpose are listed in `INTENDED` with the reason, and the rewrite's promise is checked instead.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main

import hermes.tools
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec.code.handler import execute_code
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = [pytest.mark.platforms("linux"), requires_main]

SECRET = "sk-ant-api03-" + "Zq7xK2mP9vR4tL8wN3jH6yB1cF5dG0sA" * 2 + "-AA"
CONFIG = "code_execution:\n  timeout: 3\n  max_tool_calls: 3\n"
H = "from hermes_tools import "

# (label, arguments, seconds after which to interrupt the call)
STEPS: list[tuple[str, dict[str, Any], float]] = [
    ("print", {"code": "x = 41\nprint('hi', x)"}, 0),
    ("state-kept", {"code": "print(x + 1)"}, 0),
    ("stderr", {"code": "import sys\nprint('out')\nprint('warn', file=sys.stderr)"}, 0),
    ("subprocess-raw", {"code": "import subprocess\nsubprocess.run(['echo', 'from child'])"}, 0),
    ("error", {"code": "print('before')\n1/0"}, 0),
    ("hint-module", {"code": "import definitely_not_installed_mod"}, 0),
    ("hint-helper", {"code": "json_parse('{}')"}, 0),
    ("hint-import", {"code": H + "browser_cdp"}, 0),
    ("hint-dict", {"code": H + "read_file\nprint(read_file('a.txt').get)\n'abc'.get('x')"}, 0),
    ("read", {"code": H + "read_file\nr = read_file('a.txt')\nprint(r['content'], list(r), repr(r['text']))"}, 0),
    ("read-again", {"code": H + "read_file\nfor _ in range(2):\n    r = read_file('a.txt')\nprint(list(r))"}, 0),
    ("search-many", {"code": H + "search_files\nr = search_files('o', path='.')\n"
                             "print(sorted(r), len(r.get('matches', [])))"}, 0),
    ("write", {"code": H + "write_file\nr = write_file('made.txt', 'new text\\n')\nprint(r.get('bytes_written'))"}, 0),
    ("search", {"code": H + "search_files\nprint(search_files('hello', path='.')['total_count'])"}, 0),
    ("patch", {"code": H + "read_file, patch\nread_file('a.txt')\n"
                       "print(patch(path='a.txt', old_string='world', new_string='there').get('success'))"}, 0),
    ("terminal", {"code": H + "terminal\nr = terminal('echo shell')\nprint(r['output'], r['exit_code'])"}, 0),
    ("tool-error", {"code": H + "read_file\nprint(read_file('missing.txt'))"}, 0),
    ("budget", {"code": H + "read_file\nfor i in range(5):\n    r = read_file('a.txt')\nprint(r)"}, 0),
    ("secret", {"code": f"print('key={SECRET}')\nprint('token {SECRET}')"}, 0),
    ("big", {"code": "print('A' * 30000 + 'B' * 30000)"}, 0),
    ("reset", {"code": "print('x' in dir())", "reset": True}, 0),
    ("exit", {"code": "print('bye')\nraise SystemExit(3)"}, 0),
    ("after-exit", {"code": "print('fresh')"}, 0),
    ("timeout", {"code": "import time\nprint('start')\ntime.sleep(10)"}, 0),
    ("after-timeout", {"code": "print('y' in dir())"}, 0),
    ("interrupt", {"code": "import time\ntime.sleep(10)"}, 1.0),
    ("command", {"command": "ls"}, 0),
    ("empty", {"code": "   "}, 0),
    ("not-str", {"code": 12}, 0),
]

INTENDED: dict[str, str] = {
    "interrupt": "main appends the turn's interrupt reason to the marker; the rewrite's cancel reason here is the "
                 "test's own word, so only the shape is compared (status, exit_code, error).",
}

MAIN = r'''
import json, os, sys, threading
payload = json.load(sys.stdin)
from tools.code_execution_tool import _execute_code_handler
from tools.context import set_interrupt
out = []
for label, args, interrupt in payload["steps"]:
    timer = None
    if interrupt:
        me = threading.get_ident()
        timer = threading.Timer(interrupt, lambda: set_interrupt(True, me))
        timer.start()
    out.append(_execute_code_handler(dict(args), task_id="diff-task", session_id="diff-session"))
    if timer:
        timer.join()
        set_interrupt(False, threading.get_ident())
from tools.code_kernel import shutdown_all_kernels
shutdown_all_kernels()
print(json.dumps(out))
'''


def _prepare(root: Path) -> tuple[Path, Path]:
    work, home = root / "work", root / "home"
    work.mkdir(parents=True)
    home.mkdir()
    (root / "tmp").mkdir()
    (home / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (work / "a.txt").write_text("hello\nworld\n", encoding="utf-8")
    return work, home


def _main(root: Path) -> list[str]:
    work, home = _prepare(root)
    env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(work), "TMPDIR": str(root / "tmp")}
    done = subprocess.run([str(launcher()), "python", "-c", MAIN], input=json.dumps({"steps": STEPS}),
                          capture_output=True, text=True, env=env, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(root: Path) -> list[str]:
    work, home = _prepare(root)
    environ = {"PATH": os.environ["PATH"], "HOME": str(root), "TMPDIR": str(root / "tmp")}
    ctx = ToolContext(home=Home.at(home), cwd=work, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                      session_id="diff-session", platform="cli", state=ConversationState())
    out = []
    try:
        for _label, args, interrupt in STEPS:
            timer = threading.Timer(interrupt, ctx.cancel.set, args=("interrupted",)) if interrupt else None
            if timer:
                timer.start()
            out.append(execute_code(dict(args), ctx))
            if timer:
                timer.join()
                ctx = dataclasses.replace(ctx, cancel=type(ctx.cancel)())
    finally:
        ctx.state.close()
    return out


def _traceback(text: str) -> str:
    """Only the script's own frames: the runner that execs a cell is each side's own program."""
    if "Traceback (most recent call last):" not in text:
        return text
    lines, kept, skip = text.split("\n"), [], False
    for line in lines:
        if line.startswith('  File "'):
            skip = not line.startswith('  File "<cell>"')
        elif not line.startswith("    "):
            skip = False
        if not skip:
            kept.append(line)
    return "\n".join(kept)


def _mask(text: str, root: Path) -> Any:
    def walk(v: Any, key: str = "") -> Any:
        if isinstance(v, dict):
            return {k: walk(x, k) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x, key) for x in v]
        if key == "duration_seconds":
            return "<t>"
        if isinstance(v, str):
            v = _traceback(v.replace(str(root), "$ROOT"))
            v = re.sub(r"hermes_kernel_[A-Za-z0-9_]+", "hermes_kernel_<tmp>", v)
            v = re.sub(r" at 0x[0-9a-f]+>", " at 0x<addr>>", v)
            return re.sub(r"stdout-[0-9a-f]{12}\.txt", "stdout-<digest>.txt", v)
        return v
    return walk(json.loads(text))


def test_execute_code_answers_as_main() -> None:
    with tempfile.TemporaryDirectory(prefix="code-diff-") as tmp:
        sides = {}
        for side, run in (("main", _main), ("ours", _ours)):
            root = Path(tmp, side)
            results = run(root)
            files = sorted(str(p.relative_to(root / "work")) for p in (root / "work").rglob("*"))
            sides[side] = ([_mask(r, root) for r in results], files)
    assert sides["ours"][1] == sides["main"][1]
    # The approval gate's command scanner is landing on another branch; until it does, a script's
    # terminal() call cannot clear the gate here and the step is not compared.
    terminal_ok = any((Path(hermes.tools.__file__).parent / "approval").glob("detect*"))
    differences = []
    for (label, *_), mine, theirs in zip(STEPS, sides["ours"][0], sides["main"][0], strict=True):
        if label in INTENDED:
            assert {k: mine.get(k) for k in ("status", "exit_code", "error")} == \
                   {k: theirs.get(k) for k in ("status", "exit_code", "error")}, label
            continue
        if not terminal_ok and label == "terminal":
            continue
        if mine != theirs or list(mine) != list(theirs):
            differences.append(f"{label}:\n  main: {json.dumps(theirs)[:1500]}\n  ours: {json.dumps(mine)[:1500]}")
    assert not differences, "\n".join(differences)
