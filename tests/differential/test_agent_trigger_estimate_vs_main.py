"""The compaction trigger prices a conversation as `main` does. Each scripted conversation (short chat
rows, many small tool calls, long tool outputs, reasoning replies) runs through `main`'s `AIAgent`
(in-process under `main`'s interpreter, the driver below) and through `Session`, against a provider
whose usage counts only the rows after the system message plus a constant, so both sides read the
same usage for the same rows. Before each request both sides' figures are compared:

- with a reading (every request after a turn's first reply): the reading plus `main`'s estimate of
  the rows since (`agent/usage_anchor.py:anchored_context_tokens`, rows as `main` holds them);
- without one (a usage-less provider, a fresh session): the whole request as `main` prices it,
  the copy it sends (`agent/turn_request_assembly.py`) and, at a turn's start once there are more
  rows than it protects, the rows it holds (`agent/turn_context.py:_preflight_request_tokens`).
  A bare `AIAgent`'s prompt and tools[] differ from a session's, so this figure is taken over our
  rows with `main`'s prompt and tools[], and the rows' part is compared.

Target: within 2% of `main`'s rows part on every request. The rewrite's figure exists only inside
`Gauge.reading` (no event carries it below the trigger), so it is read by wrapping that method;
the wrapper calls through and changes nothing.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.agent.compaction import Gauge
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not os.environ.get("HERMES_MAIN") or not oneshot.available(),
                                reason="set HERMES_MAIN to main's checkout")

CONFIG = "compression:\n  protect_last_n: 4\n"   # `main`'s turn-start estimate runs past 3 + 4 + 1 rows
PREFIX_TOKENS = 5000
TOLERANCE = 0.02

DRIVER = r'''
import functools, json, os, sys
from pathlib import Path

spec = json.loads(Path(sys.argv[1]).read_text())
os.environ["HERMES_HOME"] = spec["home"]
sys.path.insert(0, spec["checkout"])
import agent.conversation_loop as loop
from agent.model_metadata import (_estimate_tools_tokens_rough, estimate_messages_tokens_rough,
                                  estimate_request_tokens_rough)
from agent.turn_context import _should_run_preflight_estimate
from run_agent import AIAgent

seen, first = [], [False]
assemble = loop.assemble_api_request


@functools.wraps(assemble)
def recording(agent, **kw):
    out = assemble(agent, **kw)
    rows, comp, tools = kw["messages"], agent.context_compressor, agent.tools or None
    tool_tokens = _estimate_tools_tokens_rough(tools) if tools else 0
    system = out.api_messages[0]["content"]
    held = estimate_request_tokens_rough(rows, system_prompt=system, tools=tools)
    gate = _should_run_preflight_estimate(rows, comp.protect_first_n, comp.protect_last_n, comp.threshold_tokens)
    sent = out.approx_tokens + tool_tokens
    anchor = getattr(agent, "_usage_anchor", None)
    seen.append({"pressure": out.request_pressure_tokens, "anchored": bool(agent._request_pressure_anchored),
                 "reading": int(anchor["prompt_tokens"]) + int(anchor.get("completion_tokens") or 0)
                 if agent._request_pressure_anchored else 0,
                 "whole": max(sent, held) if first[0] and gate else sent, "turn_start": first[0],
                 "prefix": estimate_messages_tokens_rough(out.api_messages[:1]) + tool_tokens, "system": system})
    first[0] = False
    return out


loop.assemble_api_request = recording
agent = AIAgent(base_url=spec["url"], api_key="sk-fake-key-for-tests", provider="custom", model="fake-model",
                quiet_mode=True, platform="cli", session_id="estimate-case")
history = None
for prompt in spec["prompts"]:
    first[0] = True
    history = agent.run_conversation(prompt, conversation_history=history)["messages"]
print(json.dumps({"requests": seen, "tools": agent.tools}))
'''


def _read(path: str) -> dict[str, Any]:
    return {"name": "read_file", "arguments": {"path": path}}


def _term(command: str) -> dict[str, Any]:
    return {"name": "terminal", "arguments": {"command": command}}


CASES: dict[str, tuple[list[dict[str, Any]], list[str]]] = {
    "short_chat": ([{"text": f"Answer {i}: yes."} for i in range(6)], [f"Question {i}?" for i in range(6)]),
    "tool_heavy": ([{"tool_calls": [_read("a.txt"), _read("b.txt")]},
                    {"tool_calls": [_term("echo hi"), _read("c.txt")]},
                    {"tool_calls": [_term("echo three words")]}, {"text": "Read them all."},
                    {"tool_calls": [_read("d.txt")]}, {"tool_calls": [_term("echo two"), _term("echo three")]},
                    {"text": "Done again."}, {"text": "Nothing more."}], ["Read the files.", "Again please.", "Bye."]),
    "long_outputs": ([{"tool_calls": [_term("cat big1.txt")]}, {"tool_calls": [_read("big2.txt")]}, {"text": "Long."},
                      {"tool_calls": [_term("cat big3.txt")]}, {"text": "Longer."}, {"text": "Ok."}],
                     ["Show big files.", "One more.", "Thanks."]),
    "reasoning": ([{"reasoning": "Let me think about the files. " * 20, "tool_calls": [_read("a.txt")]},
                   {"reasoning": "The file says hello; answer. " * 15, "text": "It says hello."},
                   {"reasoning": "Second turn thinking. " * 10, "tool_calls": [_term("echo hi"), _read("b.txt")]},
                   {"reasoning": "Wrap up. " * 30, "text": "All good."},
                   {"reasoning": "Short. " * 40, "text": "Yes."}], ["What is in a.txt?", "And echo?", "Sure?"]),
}


def _prepare(work: Path) -> None:
    for name, lines in (("a.txt", 5), ("b.txt", 20), ("c.txt", 40), ("d.txt", 9)):
        (work / name).write_text("".join(f"line {i} of {name}\n" for i in range(lines)))
    for name, lines in (("big1.txt", 600), ("big2.txt", 500), ("big3.txt", 800)):
        (work / name).write_text("".join(f"{i:05d} the quick brown fox jumps over the dog\n" for i in range(lines)))


def converse(side: str, root: Path, case: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    steps, prompts = CASES[case]
    home, work = root / side / "home", root / side / "work"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    _prepare(work)
    server = fake_provider.serve(steps, root / side / "requests.jsonl", "Fake title", measured=True,
                                 prefix_tokens=PREFIX_TOKENS)
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n{CONFIG}")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
    try:
        if side == "main":
            driver, spec = root / "main_driver.py", root / "spec.json"
            driver.write_text(DRIVER)
            spec.write_text(json.dumps({"checkout": os.environ["HERMES_MAIN"], "home": str(home), "url": url,
                                        "prompts": prompts}))
            done = subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(driver), str(spec)],
                                  env=env, cwd=work, capture_output=True, text=True, timeout=300)
            assert done.returncode == 0, done.stderr[-3000:]
            return json.loads(done.stdout.strip().splitlines()[-1])
        seen: list[dict[str, Any]] = []
        reading = Gauge.reading

        def recording(gauge: Gauge, system: str, rows: Any, tools: Any, policy: Any, **kw: Any) -> int | None:
            before = (gauge.tokens, gauge.rows, gauge.awaiting)
            out = reading(gauge, system, rows, tools, policy, **kw)
            seen.append({"figure": out, "anchored": bool(before[0] and before[1] <= len(rows) and not before[2]),
                         "reading": before[0], "rows": [dict(r) for r in rows], "policy": policy, **kw})
            return out

        monkeypatch.setattr(Gauge, "reading", recording)
        with Session.open(Home.at(home), environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
            for prompt in prompts:
                session.run_turn(prompt)
        monkeypatch.undo()
        return seen
    finally:
        server.shutdown()
        server.server_close()


def compare(theirs: dict[str, Any], ours: list[dict[str, Any]]) -> list[str]:
    """One line per request and figure: `main`'s and ours (the prompt and tools[] alone, the rows'
    part of a whole request, what follows a reading), marked OFF past the tolerance."""
    lines, tools = [], theirs["tools"]
    assert len(ours) == len(theirs["requests"])
    for n, (m, o) in enumerate(zip(theirs["requests"], ours, strict=True), 1):
        prefix = Gauge().reading(m["system"], [], tools, o["policy"])
        whole = Gauge().reading(m["system"], o["rows"], tools, o["policy"], turn_start=o.get("turn_start", False))
        assert prefix is not None and whole is not None
        checks = [("prompt and tools", prefix, m["prefix"])] if n == 1 else []
        checks.append(("whole", whole - prefix, m["whole"] - m["prefix"]))
        if m["anchored"] or o["anchored"]:
            assert (o["anchored"], o["reading"]) == (m["anchored"], m["reading"]), ("the reading", n)
            checks.append(("since reading", o["figure"] - o["reading"], m["pressure"] - m["reading"]))
        for label, mine, main in checks:
            off = abs(mine - main) > TOLERANCE * main if label != "prompt and tools" else mine != main
            lines.append(f"request {n} {label}: main {main} ours {mine} ({(mine - main) / max(main, 1):+.2%})"
                         + (" OFF" if off else ""))
    return lines


@pytest.mark.parametrize("case", sorted(CASES))
def test_trigger_estimate_agrees_with_main(tmp_path: Path, case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    theirs = converse("main", tmp_path, case, monkeypatch)
    ours = converse("ours", tmp_path, case, monkeypatch)
    lines = compare(theirs, ours)
    print(f"{case}:", *lines, sep="\n  ")
    assert not [line for line in lines if line.endswith("OFF")], "\n".join(lines)
