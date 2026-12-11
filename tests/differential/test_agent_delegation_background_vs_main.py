"""delegate_task's background path against `main`: the same scripted conversation through `main`'s
`AIAgent` (driven as a CLI session by `main_background.py`, which plays the CLI's between-turn
drain, claim and acknowledge) and through `Session` (`notices()` and `deliver` between turns).

Compared: the `delegate_task` definition the model is sent, every chat message after the system
message (the parent's, with the dispatch payload and each completion message, and each child's),
and the completion texts in delivery order, each claimed once (a second claim is refused). The
system message and the rest of tools[] are not compared: a bare `AIAgent` and a CLI `Session`
build different prompt surfaces by construction (`test_agent_redirect_vs_main.py` does the same).
Random ids, durations, clock stamps and paths are normalized. Skipped where `main` is not on this
machine.

Cases:
- `groups`: `delegation.independent_completions` on; two tasks share group g1, one is alone in g2,
  one has no group: three units, one message each, as each finishes.
- `one_unit`: the default; the same call with groups returns as one message.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot, routed_provider
from tests.differential.intended import as_intended

from hermes.agent import Session, SessionOptions, render
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
TOOLSETS = ["delegation", "terminal"]
PROMPT = "Please delegate the four checks."


def _delegate(**arguments: object) -> dict:
    return {"tool_calls": [{"name": "delegate_task", "arguments": arguments}]}


FOUR_TASKS = [{"goal": "ALPHA-GOAL: check the alpha file", "group": "g1"},
              {"goal": "BRAVO-GOAL: check the bravo file", "group": "g1"},
              {"goal": "CHARLIE-GOAL: check the charlie file", "group": "g2"},
              {"goal": "DELTA-GOAL: check the delta file", "context": "DELTA-CONTEXT: be brief"}]
CHILDREN = {"ALPHA-GOAL": [{"text": "alpha is fine"}],
            "BRAVO-GOAL": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "ls"}}]},
                           {"text": "bravo is fine"}],
            "DELTA-GOAL": [{"text": "delta is fine", "delay": 2.0}],
            "CHARLIE-GOAL": [{"text": "charlie is fine", "delay": 4.0}]}
CASES: dict[str, tuple[dict[str, list[dict]], str]] = {
    "groups": ({"": [_delegate(tasks=FOUR_TASKS), {"text": "Dispatched four in three units."},
                     {"text": "Ack g1."}, {"text": "Ack delta."}, {"text": "Ack g2."}], **CHILDREN},
               "delegation:\n  independent_completions: true\n"),
    "one_unit": ({"": [_delegate(tasks=FOUR_TASKS), {"text": "Dispatched four."}, {"text": "Ack all."}], **CHILDREN},
                 ""),
}

_NORMALIZE = ((re.compile(r"deleg_[0-9a-f]{8}"), "deleg_ID"), (re.compile(r"sa-(\d+)-[0-9a-f]{8}"), r"sa-\1-ID"),
              (re.compile(r'("(?:total_)?duration_seconds": )[0-9.]+'), r"\g<1>0"),
              (re.compile(r'(\\"(?:total_)?duration_seconds\\": )[0-9.]+'), r"\g<1>0"),
              (re.compile(r"Dispatched: \S+ \S+ \(\S+ ago\)"), "Dispatched: STAMP (AGE ago)"),
              (re.compile(r"Total duration: [0-9.]+s"), "Total duration: Ns"),
              (re.compile(r"(api_calls=\d+, )[0-9.]+s\)"), r"\g<1>Ns)"))


def _clean(text: str, root: Path, side: str) -> str:
    text = text.replace(str(root / side), "$ROOT")
    for pattern, replacement in _NORMALIZE:
        text = pattern.sub(replacement, text)
    return text


def _first_user(body: dict) -> str:
    return next((str(m.get("content")) for m in body["messages"] if m.get("role") == "user"), "")


def _requests(log: Path) -> list[dict]:
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if line] if log.exists() else []


def _main_side(root: Path, url: str, config: str) -> list[str]:
    home, work = root / "main" / "home", root / "main" / "work"
    spec = root / "main" / "spec.json"
    spec.write_text(json.dumps({"checkout": str(CHECKOUT), "home": str(home), "url": url, "toolsets": TOOLSETS,
                                "prompt": PROMPT}))
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
               TERMINAL_CWD=str(work))
    driver = Path(__file__).with_name("main_background.py")
    done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), str(driver), str(spec)], env=env, cwd=work,
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert all(out["refused_again"]), "main delivered a completion twice"
    return out["frames"]


def _our_side(root: Path, units: int) -> list[str]:
    home, work = root / "ours" / "home", root / "ours" / "work"
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(root / "ours"), "HERMES_HOME": str(home), "TZ": "UTC"}
    frames: list[str] = []
    options = SessionOptions(source="cli", toolsets=tuple(TOOLSETS))
    with Session.open(Home.at(home), environ=env, cwd=work, options=options) as session:
        session.run_turn(PROMPT)
        deadline = time.monotonic() + 60
        while len(frames) < units and time.monotonic() < deadline:
            for notice in session.notices():
                frames.append(render(notice))
                session.deliver(notice)
            time.sleep(0.2)
        assert session.notices() == [], "a completion was offered again after its delivery"
    return frames


def converse(side: str, root: Path, case: str) -> tuple[list[str], list[dict]]:
    queues, config = CASES[case]
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    (work / "hello.txt").write_text("hello\n")
    server = routed_provider.serve(queues, log)
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n"
                                          + config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        units = 3 if "independent_completions" in config else 1
        frames = _main_side(root, url, config) if side == "main" else _our_side(root, units)
    finally:
        server.shutdown()
        server.server_close()
    port = f"127.0.0.1:{server.server_address[1]}"
    return ([_clean(f, root, side) for f in frames],
            [json.loads(_clean(json.dumps(b, ensure_ascii=False).replace(port, "$PORT"), root, side))
             for b in _requests(log) if b.get("tools")])


def _delegate_tool(body: dict) -> dict[str, Any]:
    return next(t for t in body["tools"] if t["function"]["name"] == "delegate_task")


def _by_conversation(requests: list[dict], markers: list[str]) -> dict[str, list[list[dict]]]:
    grouped: dict[str, list[list[dict]]] = {}
    for body in requests:
        key = next((m for m in markers if m and m in _first_user(body)), "")
        grouped.setdefault(key, []).append(body["messages"][1:])
    return grouped


@pytest.mark.parametrize("case", sorted(CASES))
def test_background_delegation_matches_main(case: str, tmp_path: Path) -> None:
    main_frames, main_requests = converse("main", tmp_path, case)
    ours_frames, ours_requests = converse("ours", tmp_path, case)
    assert ours_frames == as_intended(main_frames)
    assert _delegate_tool(ours_requests[0]) == _delegate_tool(main_requests[0])
    markers = list(CASES[case][0])
    main_groups = as_intended(_by_conversation(main_requests, markers))
    ours_groups = _by_conversation(ours_requests, markers)
    assert sorted(ours_groups) == sorted(main_groups)
    for key, theirs in main_groups.items():
        assert ours_groups[key] == theirs, f"{key or 'parent'} messages differ"
