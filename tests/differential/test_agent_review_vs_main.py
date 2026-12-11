"""The background memory/skill review does what `main`'s does.

The same scripted conversation runs through `main` (its `AIAgent` driven in-process by
`main_review.py` under `b.sh`, the review's lines taken from `background_review_callback`) and
through `Session` (lines from `Session.on_review`), with a low nudge interval. Compared: every chat
request after the system message (the turns' and the review fork's, in order), what the fork's
requests share with the turn's on each side (cache parity: the same system message and tools[]; the
two sides' tools[] differ by construction, a bare `AIAgent` against a CLI session), the memory files
after it, and the lines the user is shown.

Cases:
- `memory`: a memory review that adds an entry (`on`: "Memory updated").
- `verbose`: two entries to the user profile, quoted (`display.memory_notifications: verbose`).
- `off`: the entry is written, nothing is shown.
- `nothing`: the review answers "Nothing to save.": no write, no line.
- `denied`: the review calls `terminal`: refused in `main`'s words, the review goes on.
- `cut`: the next turn starts while the review's request is still waiting: the review is cut, nothing
  written or shown, and the next turn's request carries none of the review's rows.
- `skill`: both reviews due (the combined prompt); the fork's requests match up to `skill_manage`,
  whose handler this tree does not have yet (it is `rw/tools`' `manage.py`): the write itself is xfail.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
MEMORY_ONLY = "memory:\n  nudge_interval: 1\nskills:\n  creation_nudge_interval: 0\n"


def _memory(target: str, *texts: str) -> dict[str, Any]:
    ops = [{"action": "add", "content": text} for text in texts]
    return {"tool_calls": [{"name": "memory", "arguments": {"target": target, "operations": ops}}]}


SKILL = {"tool_calls": [{"name": "skill_manage", "arguments": {"operations": [{
    "action": "create", "name": "tea-making",
    "content": "---\nname: tea-making\ndescription: Use when making tea. Steep three minutes.\n---\n\n# Tea\n\n"
               "1. Boil water.\n"}]}}]}
# name -> (steps, prompts, config, notifications, gates)
CASES: dict[str, tuple[list[dict[str, Any]], list[str], str, str, list[int]]] = {
    "memory": ([{"text": "Noted."}, _memory("memory", "User likes green tea."), {"text": "Saved."}],
               ["I like green tea. Remember that."], MEMORY_ONLY, "on", []),
    "verbose": ([{"text": "Hi Ana."}, _memory("user", "Name is Ana.", "Likes green tea."), {"text": "Saved."}],
                ["I am Ana and I like green tea."], MEMORY_ONLY, "verbose", []),
    "off": ([{"text": "Noted."}, _memory("memory", "User likes green tea."), {"text": "Saved."}],
            ["I like green tea. Remember that."], MEMORY_ONLY, "off", []),
    "nothing": ([{"text": "Four."}, {"text": "Nothing to save."}], ["What is 2 + 2?"], MEMORY_ONLY, "on", []),
    "denied": ([{"text": "Noted."}, {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
                {"text": "Nothing to save."}], ["I like green tea."], MEMORY_ONLY, "on", []),
    "cut": ([{"text": "Noted."}, {"text": "", "delay": 6.0}, {"text": "Sure."}, {"text": "Nothing to save."}],
            ["I like green tea.", "And biscuits."], MEMORY_ONLY, "on", [0, 2]),
    "skill": ([{"text": "Boil, then steep."}, SKILL, {"text": "Saved the procedure."}], ["How do I make tea?"],
              "memory:\n  nudge_interval: 1\nskills:\n  creation_nudge_interval: 1\n", "on", []),
}


# What `main` showed and how many chat requests it sent, so a case cannot pass by both sides doing nothing.
SAID = "💾 Self-improvement review: "
EXPECTED = {"memory": ([SAID + "Memory updated"], 3),
            "verbose": ([SAID + "User profile \u2795 Name is Ana. · User profile \u2795 Likes green tea."], 3),
            "off": ([], 3), "nothing": ([], 2), "denied": ([], 3), "cut": ([], 4)}


def _chats(log: Path) -> int:
    if not log.exists():
        return 0
    return sum(1 for line in log.read_text().splitlines() if '"/v1/chat/completions"' in line and '"tools"' in line)


def _settle() -> None:
    deadline = time.monotonic() + 60
    while any(t.name == "bg-review" for t in threading.enumerate()) and time.monotonic() < deadline:
        time.sleep(0.05)


def _ours(home: Path, work: Path, env: dict[str, str], log: Path, prompts: list[str], gates: list[int]) -> list[str]:
    lines: list[str] = []
    with Session.open(Home.at(home), environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
        session.on_review(lambda saved: lines.append(saved.summary()))
        for n, prompt in enumerate(prompts):
            gate = gates[n] if n < len(gates) else 0
            if gate:
                while _chats(log) < gate:
                    time.sleep(0.02)
            else:
                _settle()
            session.run_turn(prompt)
        _settle()
    return lines


def converse(side: str, root: Path, case: str) -> dict[str, Any]:
    steps, prompts, config, notifications, gates = CASES[case]
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    server = fake_provider.serve(steps, log, "Fake title")
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n"
                                          f"{config}display:\n  memory_notifications: {notifications}\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
        if side == "main":
            spec = root / side / "spec.json"
            spec.write_text(json.dumps({"checkout": str(CHECKOUT), "home": str(home), "url": url, "log": str(log),
                                        "prompts": prompts, "notifications": notifications, "gates": gates}))
            driver = Path(__file__).with_name("main_review.py")
            done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), str(driver), str(spec)], env=env, cwd=work,
                                  capture_output=True, text=True, timeout=300)
            assert done.returncode == 0, done.stderr[-3000:]
            lines = json.loads(done.stdout.strip().splitlines()[-1])["lines"]
        else:
            lines = _ours(home, work, env, log, prompts, gates)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    chats = [b for b in bodies if b.get("tools")]
    memories = {p.name: p.read_text() for p in sorted((home / "memories").glob("*.md"))} \
        if (home / "memories").is_dir() else {}
    return {"requests": [c["messages"][1:] for c in chats], "systems": [c["messages"][0] for c in chats],
            "tools": [c["tools"] for c in chats], "lines": lines, "memories": memories,
            "skills": sorted(p.name for p in (home / "skills").glob("tea-*")) if (home / "skills").is_dir() else []}


def _parity(side: dict[str, Any]) -> None:
    """The fork's first request is the turn's next request: same system message, same tools[]."""
    assert len(set(json.dumps(s, sort_keys=True) for s in side["systems"])) == 1
    assert len(set(json.dumps(t, sort_keys=True) for t in side["tools"])) == 1


@pytest.mark.parametrize("case", sorted(set(CASES) - {"skill"}))
def test_review_does_what_main_does(tmp_path: Path, case: str) -> None:
    theirs = converse("main", tmp_path, case)
    ours = converse("ours", tmp_path, case)
    _parity(theirs)
    _parity(ours)
    assert (theirs["lines"], len(theirs["requests"])) == EXPECTED[case]
    assert bool(theirs["memories"]) == (case in ("memory", "verbose", "off"))
    assert ours["requests"] == theirs["requests"]
    assert ours["memories"] == theirs["memories"]
    assert ours["lines"] == theirs["lines"]


def test_skill_review_asks_what_main_asks(tmp_path: Path) -> None:
    theirs = converse("main", tmp_path, "skill")
    ours = converse("ours", tmp_path, "skill")
    _parity(ours)
    # the turn, then the fork's first request with the combined prompt
    assert ours["requests"][:2] == theirs["requests"][:2]
    assert ours["requests"][2][:-1] == theirs["requests"][2][:-1]   # up to skill_manage's result
    # the fork's skill write lands as main's does (the skill_manage handler from rw/tools)
    assert ours["skills"] == theirs["skills"]
    assert ours["lines"] == theirs["lines"]
