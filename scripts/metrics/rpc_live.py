"""One streamed turn with a tool call and reasoning through `python -m hermes.rpc --stdio`, twice: once
against the scripted fake model (`tests/e2e/fake_provider.py`) and once against a real model on
OpenRouter, so the event sequence a client sees can be compared.

Opt-in and not a test: it runs only when the operator's key file exists, reads the key into the
server process's environment alone (never a file in the home, never a command line), and spends a
handful of calls on a cheap model.

    python scripts/metrics/rpc_live.py OUT_DIR [--model openai/gpt-oss-120b]

Writes `OUT_DIR/{fake,live}.events.json` (every event, deltas included) and `OUT_DIR/summary.txt`
(the sequences with runs of deltas folded, where usage arrived, empty deltas, offsets checked).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
KEY_FILE = Path("/home/dev/workspaces/_refs/secrets/openrouter.env")
PROMPT = ("Use the terminal tool to run `echo live-check-42`, then tell me in one short sentence what it printed.")
_spec = importlib.util.spec_from_file_location("fake_provider_live", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
FAKE = [{"reasoning": "The user wants a command run. I will call the terminal tool.",
         "tool_calls": [{"name": "terminal", "arguments": {"command": "echo live-check-42"}}]},
        {"reasoning": "It printed the marker.", "text": "It printed live-check-42."}]


def _key() -> str:
    for line in KEY_FILE.read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "OPENROUTER_API_KEY" and value.strip():
            return value.strip()
    raise SystemExit("no OPENROUTER_API_KEY in the key file")


def run(home: Path, extra_env: dict[str, str], timeout: float = 180) -> list[dict[str, Any]]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "OPENROUTER_", "OPENAI_"))}
    env |= {"HERMES_HOME": str(home), "TZ": "UTC", "NO_COLOR": "1"} | extra_env
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home)
    assert proc.stdin is not None and proc.stdout is not None
    events: list[dict[str, Any]] = []
    started = time.monotonic()

    def send(ident: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}) + "\n")
                         .encode())
        proc.stdin.flush()
        while True:
            message = json.loads(proc.stdout.readline())
            if message.get("method") == "event":
                events.append(message["params"] | {"t": round(time.monotonic() - started, 3)})
                continue
            return message

    try:
        send(1, "hello", {"protocol": 1, "client": "live"})
        send(2, "session.follow", {"session": "live-1"})
        reply = send(3, "turn.send", {"session": "live-1", "request": "live-r1", "text": PROMPT,
                                      "create": {"source": "tui"}})
        assert "result" in reply, reply
        deadline = time.monotonic() + timeout
        while not any(e["event"]["kind"] == "turn.finished" for e in events):
            assert time.monotonic() < deadline, "no turn.finished in time"
            message = json.loads(proc.stdout.readline())
            if message.get("method") == "event":
                events.append(message["params"] | {"t": round(time.monotonic() - started, 3)})
    finally:
        proc.stdin.close()
        proc.wait(timeout=20)
    return events


def summary(name: str, events: list[dict[str, Any]]) -> list[str]:
    lines = [f"== {name}: {len(events)} events"]
    folded: list[str] = []
    offsets: dict[str, int] = {}
    problems: list[str] = []
    for frame in events:
        event = frame["event"]
        kind = event["kind"]
        label = kind
        if kind in ("text.delta", "reasoning.delta"):
            key = f"{kind}:{event['message']}"
            if event["text"] == "":
                problems.append(f"empty {kind} at seq {frame['seq']}")
            if event["offset"] != offsets.get(key, 0):
                problems.append(f"{kind} offset {event['offset']} expected {offsets.get(key, 0)} at seq {frame['seq']}")
            offsets[key] = event["offset"] + len(event["text"])
        elif kind == "turn.phase":
            label = f"turn.phase({event['phase']})"
        elif kind == "message.committed":
            label = f"message.committed({event['message']['role']})"
        elif kind == "tool.started":
            label = f"tool.started({event['name']})"
        elif kind == "turn.finished":
            usage = event.get("usage") or {}
            label = (f"turn.finished({event['outcome']}; api_calls={usage.get('api_calls')}, "
                     f"in={usage.get('input_tokens')}, out={usage.get('output_tokens')}, "
                     f"reasoning={usage.get('reasoning_tokens')}, context={usage.get('context_tokens')})")
        if folded and folded[-1].split(" x")[0] == label and kind.endswith(".delta"):
            head, _, count = folded[-1].partition(" x")
            folded[-1] = f"{head} x{int(count or 1) + 1}"
        else:
            folded.append(label)
    lines += [f"  {item}" for item in folded]
    lines += [f"  PROBLEM {p}" for p in problems] or ["  no empty deltas, offsets contiguous"]
    return lines


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--model", default="openai/gpt-oss-120b")
    args = parser.parse_args()
    if not KEY_FILE.exists():
        print("skipped: no key file")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    report: list[str] = []
    with tempfile.TemporaryDirectory(prefix="rpc-live-") as scratch:
        fake_home, live_home = Path(scratch) / "fake", Path(scratch) / "live"
        fake_home.mkdir()
        live_home.mkdir()
        server = fake_provider.serve(FAKE, Path(scratch) / "fake-requests.jsonl")
        try:
            (fake_home / "config.yaml").write_text(
                "model:\n  provider: custom\n  default: fake-model\n"
                f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
            fake = run(fake_home, {"OPENAI_API_KEY": "sk-fake"})
        finally:
            server.shutdown()
        (live_home / "config.yaml").write_text(f"model:\n  provider: openrouter\n  default: {args.model}\n")
        live = run(live_home, {"OPENROUTER_API_KEY": _key()})
    for name, events in (("fake", fake), ("live", live)):
        (args.out / f"{name}.events.json").write_text(json.dumps(events, indent=1, ensure_ascii=False))
        report += summary(f"{name} ({'fake model' if name == 'fake' else args.model})", events)
    (args.out / "summary.txt").write_text("\n".join(report) + "\n")
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
