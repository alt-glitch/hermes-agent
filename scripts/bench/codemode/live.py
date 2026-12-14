"""Code mode against plain tool calls with a real model through OpenRouter (opt-in; spends the operator's money).

    .venv/bin/python scripts/bench/codemode/live.py --out <dir> [--model openai/gpt-4.1-mini] [--repeat 1]

The same three tasks as `scripted.py`, now with the model choosing its calls: `plain` offers the file and terminal
tools; `code` adds execute_code with `code_execution.code_mode` on. Measured from the real `hermes -z --usage-file`
report: model requests (round trips), input and output tokens, cost, wall time; success is the expected fact in the
final answer. The key is read from `_refs/secrets/openrouter.env` into the child's environment only, never printed
or written; the run skips when the file is absent.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from scripted import AUDIT, CHAIN, PROBE, Task

HERMES = Path(sys.executable).with_name("hermes")
SECRET = Path("/home/dev/workspaces/_refs/secrets/openrouter.env")
CHECKS = "\n".join(f"{i}: {c}" for i, c in enumerate(
    [f"python3 -c \"import sys; print('check {i} ' + 'x' * 400); sys.exit({1 if i in (2, 4) else 0})\""
     for i in range(6)]))
PROMPTS = {
    AUDIT.name: ("Find every .py file in the current directory that defines a function named `handler`. Report how "
                 "many lines each of those files has and which one is the longest.", ("mod09",)),
    CHAIN.name: ("Start with step0.txt in the current directory. The last line of each file says `NEXT: <file>`. "
                 "Follow the chain until a file's last line starts with END, and report the secret value on that "
                 "line.", ("4242",)),
    PROBE.name: (f"Run each of these six commands and tell me which ones exit with a non-zero status:\n{CHECKS}",
                 ("2", "4")),
}


def _key() -> str:
    for line in SECRET.read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "OPENROUTER_API_KEY" and value.strip():
            return value.strip()
    raise SystemExit("no OPENROUTER_API_KEY line in the secrets file")


def run(task: Task, variant: str, model: str, out: Path, key: str, attempt: int) -> dict:
    base = out / task.name / f"{variant}-{attempt}"
    home, work = base / "home", base / "work"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    task.setup(work)
    extra = "code_execution:\n  code_mode: true\n" if variant == "code" else ""
    (home / "config.yaml").write_text(f"model:\n  provider: openrouter\n  default: {model}\n"
                                      f"approvals:\n  mode: off\n{extra}")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1", OPENROUTER_API_KEY=key)
    toolsets = "file,terminal,code_execution" if variant == "code" else "file,terminal"
    prompt, facts = PROMPTS[task.name]
    usage = base / "usage.json"
    started = time.monotonic()
    proc = subprocess.run([str(HERMES), "-z", prompt, "-t", toolsets, "--usage-file", str(usage)], cwd=work, env=env,
                          capture_output=True, text=True, timeout=900, check=False)
    wall = time.monotonic() - started
    report = json.loads(usage.read_text()) if usage.exists() else {}
    answer = proc.stdout.strip()
    (base / "answer.txt").write_text(answer.replace(key, "[key]"))
    (base / "stderr.txt").write_text(proc.stderr.replace(key, "[key]"))
    return {"task": task.name, "variant": variant, "attempt": attempt, "exit": proc.returncode,
            "round_trips": report.get("api_calls"), "input_tokens": report.get("input_tokens"),
            "output_tokens": report.get("output_tokens"), "cost_usd": report.get("estimated_cost_usd"),
            "wall_s": round(wall, 1), "success": proc.returncode == 0 and all(f in answer for f in facts)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", default="openai/gpt-4.1-mini")
    ap.add_argument("--repeat", type=int, default=1)
    ns = ap.parse_args()
    if not SECRET.exists():
        print("skipped: no OpenRouter key file")
        return 0
    key = _key()
    rows = []
    for attempt in range(ns.repeat):
        for task in (AUDIT, CHAIN, PROBE):
            for variant in ("plain", "code"):
                rows.append(run(task, variant, ns.model, ns.out, key, attempt))
                print(json.dumps(rows[-1]), flush=True)
    (ns.out / "results.json").write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
