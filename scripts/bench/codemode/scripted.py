"""Code mode against plain tool calls, end to end, with the scripted provider.

    .venv/bin/python scripts/bench/codemode/scripted.py --out <dir> [--delay 0.5] [--code-mode]

Each task runs the real `hermes -z` three ways against `tests/e2e/fake_provider.py --measured` (prompt tokens =
UTF-8 bytes of the request's messages and tools over four, so context growth is counted as a real provider would):

- `plain-seq`: one tool call per model request (what a cautious model does);
- `plain-batch`: every independent call in one request (the best plain tool calling can do);
- `code`: one `execute_code` program.

The steps are authored here, so round trips are fixed by construction: the measured consequences are prompt tokens
(what the model must read), completion bytes (what it must write), wall time (with `--delay` seconds of simulated
model latency per request, labelled as such) and success (the facts the final answer needs reached the model).
"""

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERMES = Path(sys.executable).with_name("hermes")
PROVIDER = ROOT / "tests" / "e2e" / "fake_provider.py"


@dataclass(frozen=True)
class Task:
    name: str
    setup: Callable[[Path], None]
    plain_seq: list[dict]
    plain_batch: list[dict]
    code: list[dict]
    facts: tuple[str, ...]             # what must reach the model for the answer to be right (program)
    plain_facts: tuple[str, ...] = ()  # the same facts as plain tool results show them (default: `facts`)


def _call(name: str, **arguments: object) -> dict:
    return {"name": name, "arguments": arguments}


def _steps(*rounds: list[dict], answer: str) -> list[dict]:
    return [{"tool_calls": calls} for calls in rounds] + [{"text": answer}]


# --- task 1: find the files defining `handler` and report their sizes (fan-out reads) ---------------------------

_SIZES = {f"mod{i:02d}.py": 40 + 37 * i for i in range(12)}


def _setup_audit(work: Path) -> None:
    for name, lines in _SIZES.items():
        body = [f"# {name}"] + [f"value_{n} = {n}  # padding line for realistic file size" for n in range(lines)]
        if int(name[3:5]) % 3 == 0:
            body.insert(5, "def handler(event):\n    return event")
        (work / name).write_text("\n".join(body) + "\n")


_HANDLERS = [n for n in _SIZES if int(n[3:5]) % 3 == 0]
_AUDIT_PROGRAM = """\
from hermes_tools import search_files, read_file
hits = search_files("def handler", target="content", path=".", file_glob="*.py")
sizes = {}
for m in hits["matches"]:
    sizes[m["path"]] = read_file(m["path"])["total_lines"]
for path, n in sorted(sizes.items(), key=lambda kv: -kv[1]):
    print(path, n)
"""
AUDIT = Task(
    "audit",
    _setup_audit,
    _steps([_call("search_files", pattern="def handler", target="content", path=".", file_glob="*.py")],
           *[[_call("read_file", path=n)] for n in _HANDLERS], answer="The largest handler module is mod09.py."),
    _steps([_call("search_files", pattern="def handler", target="content", path=".", file_glob="*.py")],
           [_call("read_file", path=n) for n in _HANDLERS], answer="The largest handler module is mod09.py."),
    _steps([_call("execute_code", code=_AUDIT_PROGRAM)], answer="The largest handler module is mod09.py."),
    ("mod09.py",),
)

# --- task 2: follow a chain of five files, each naming the next (dependent calls) --------------------------------


def _setup_chain(work: Path) -> None:
    for i in range(5):
        filler = "\n".join(f"note {n}: unrelated context that a reader must skip" for n in range(60))
        last = f"NEXT: step{i + 1}.txt" if i < 4 else "END secret=4242"
        (work / f"step{i}.txt").write_text(f"{filler}\n{last}\n")


_CHAIN_PROGRAM = """\
from hermes_tools import read_file
path = "step0.txt"
while True:
    last = read_file(path)["content"].strip().splitlines()[-1]
    if "END" in last:
        print(last.split("END", 1)[1].strip())
        break
    path = last.split("NEXT: ", 1)[1].strip()
"""
CHAIN = Task(
    "chain",
    _setup_chain,
    _steps(*[[_call("read_file", path=f"step{i}.txt")] for i in range(5)], answer="secret=4242"),
    _steps(*[[_call("read_file", path=f"step{i}.txt")] for i in range(5)], answer="secret=4242"),
    _steps([_call("execute_code", code=_CHAIN_PROGRAM)], answer="secret=4242"),
    ("secret=4242",),
)

# --- task 3: run six checks and report which fail (terminal fan-out, outputs filtered) ---------------------------

_CHECKS = [f"python3 -c \"import sys; print('check {i} ' + 'x' * 400); sys.exit({1 if i in (2, 4) else 0})\""
           for i in range(6)]
_PROBE_PROGRAM = f"""\
from hermes_tools import terminal
checks = {_CHECKS!r}
failed = [i for i, c in enumerate(checks) if terminal(c)["exit_code"] != 0]
print("failed:", failed)
"""
PROBE = Task(
    "probe",
    lambda work: None,
    _steps(*[[_call("terminal", command=c)] for c in _CHECKS], answer="Checks 2 and 4 fail."),
    _steps([_call("terminal", command=c) for c in _CHECKS], answer="Checks 2 and 4 fail."),
    _steps([_call("execute_code", code=_PROBE_PROGRAM)], answer="Checks 2 and 4 fail."),
    ("failed: [2, 4]",),
    ("check 2 x", "check 4 x", '\\"exit_code\\": 1'),
)

TASKS = (AUDIT, CHAIN, PROBE)


# --- running -------------------------------------------------------------------------------------------------------


def _requests(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_bytes().split(b"\n")[:-1]]


def _tokens(body: dict) -> int:
    return len(json.dumps({"messages": body.get("messages"), "tools": body.get("tools")},
                          ensure_ascii=False).encode()) // 4


def run(task: Task, variant: str, steps: list[dict], out: Path, delay: float, code_mode: bool) -> dict:
    base = out / task.name / variant
    home, work = base / "home", base / "work"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    task.setup(work)
    script, log = base / "steps.json", base / "requests.jsonl"
    script.write_text(json.dumps([{**s, "delay": delay} for s in steps]))
    provider = subprocess.Popen([sys.executable, str(PROVIDER), "--script", str(script), "--log", str(log),
                                 "--measured"], stdout=subprocess.PIPE, text=True)
    try:
        assert provider.stdout is not None
        port = json.loads(provider.stdout.readline())["port"]
        extra = "code_execution:\n  code_mode: true\n" if code_mode else ""
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
            f"approvals:\n  mode: off\n{extra}")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-bench\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
        started = time.monotonic()
        proc = subprocess.run([str(HERMES), "-z", f"Task: {task.name}."], cwd=work, env=env, capture_output=True,
                              text=True, timeout=600, check=False)
        wall = time.monotonic() - started
    finally:
        provider.terminate()
        provider.wait(10)
    turns = [r["body"] for r in _requests(log) if r["body"].get("tools")]
    seen = json.dumps(turns[-1]["messages"], ensure_ascii=False) if turns else ""
    facts = task.facts if variant == "code" or not task.plain_facts else task.plain_facts
    written = sum(len(json.dumps(c["arguments"])) for s in steps for c in s.get("tool_calls", ()))
    return {"task": task.name, "variant": variant, "exit": proc.returncode, "round_trips": len(turns),
            "prompt_tokens": sum(_tokens(b) for b in turns), "last_prompt_tokens": _tokens(turns[-1]) if turns else 0,
            "completion_chars": written, "wall_s": round(wall, 2),
            "success": proc.returncode == 0 and all(f in seen for f in facts)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--delay", type=float, default=0.0, help="simulated model latency per request, seconds")
    ap.add_argument("--code-mode", action="store_true", help="turn code_execution.code_mode on")
    ns = ap.parse_args()
    rows = []
    for task in TASKS:
        for variant, steps in (("plain-seq", task.plain_seq), ("plain-batch", task.plain_batch), ("code", task.code)):
            rows.append(run(task, variant, steps, ns.out, ns.delay, ns.code_mode))
            print(json.dumps(rows[-1]), flush=True)
    (ns.out / "results.json").write_text(json.dumps(rows, indent=1))
    return 0 if all(r["success"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
