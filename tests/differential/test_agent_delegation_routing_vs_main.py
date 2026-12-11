"""Where a delegated child sends its requests, against `main` (`hermes -z`, the scripted provider):
`delegation.base_url` / `api_key` / `model` / `reasoning_effort`, and the fallback chain of a pinned
child. Each request is compared with its path and its `Authorization` header (which endpoint, which
key), the body normalized as in `test_agent_delegation_vs_main.py`. Skipped where `main`'s tree is
not on this machine.

Cases:
- `direct_endpoint`: `base_url` + `api_key` + `model` + `reasoning_effort`: the child goes there, with
  that key, model and level; the parent stays on its own route.
- `endpoint_inherits_key`: `base_url` alone: the child goes there with the parent's key.
- `pinned_without_chain`: the parent has a fallback chain, the child is pinned by `delegation.model`:
  its failure stays its own (no fallback request).
- `unpinned_inherits_chain`: an unpinned child falls back on the parent's chain.
- `reasoning_off`: `delegation.reasoning_effort: false` turns the child's thinking off.
- `pinned_with_own_chain`: the same child with `delegation.fallback_providers`: it falls back there.
  `main`'s turn loop re-renders the system prompt's `Model:` line for the fallback model; this tree's
  does not (the turn loop's difference, not delegation's: reported to the agent lead). In that case
  the line, and the child's input-token count it moves, are masked.
"""
from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.differential.test_agent_delegation_vs_main import _normalized, _stop_owners

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")


def _one_child(goal: str, child: list[dict]) -> dict[str, list[dict]]:
    return {"": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [{"goal": goal}]}}]},
                 {"text": "Parent final."}], goal.split(":")[0]: child}


PARENT_CHAIN = ("fallback_providers:\n  - provider: custom\n    base_url: http://127.0.0.1:$PORT/fallback/v1\n"
                "    model: fallback-model\n")
FALLBACK = "".join(f"  {line}\n" for line in PARENT_CHAIN.splitlines())   # the same chain under `delegation:`
CASES = {
    "direct_endpoint": (_one_child("ROUTE-GOAL: say hi", [{"text": "Routed hi."}]),
                        "delegation:\n  base_url: http://127.0.0.1:$PORT/child/v1\n  api_key: sk-child-key\n"
                        "  model: child-model\n  reasoning_effort: low\n"),
    "endpoint_inherits_key": (_one_child("ROUTE-GOAL: say hi", [{"text": "Routed hi."}]),
                              "delegation:\n  base_url: http://127.0.0.1:$PORT/child/v1\n"),
    "pinned_without_chain": (_one_child("FAIL-GOAL: say hi", [{"status": 401, "error": "invalid api key"}] * 4),
                             PARENT_CHAIN + "delegation:\n  model: child-model\n"),
    "pinned_with_own_chain": (_one_child("FAIL-GOAL: say hi", [{"status": 401, "error": "invalid api key"},
                                                               {"text": "Fallback hi."}]),
                              "delegation:\n  model: child-model\n" + FALLBACK),
    "unpinned_inherits_chain": (_one_child("FAIL-GOAL: say hi", [{"status": 401, "error": "invalid api key"},
                                                                 {"text": "Fallback hi."}]), PARENT_CHAIN),
    "reasoning_off": (_one_child("ROUTE-GOAL: say hi", [{"text": "Routed hi."}]),
                      "delegation:\n  reasoning_effort: false\n"),
}


_FALLBACK_MASKS = ((re.compile(r"\\nModel: [a-z-]+\\n"), r"\\nModel: MASKED\\n"),
                   (re.compile(r'(\\"input\\": )\d+'), r"\g<1>0"))
_MASKS = {"pinned_with_own_chain": _FALLBACK_MASKS, "unpinned_inherits_chain": _FALLBACK_MASKS}


def _requests(root: Path, side: str, case: str = "") -> list[dict]:
    log = root / side / "requests.jsonl"
    out = []
    for line in log.read_text().splitlines():
        entry = json.loads(line)
        if not entry["body"].get("tools"):
            continue
        port = str(entry["headers"].get("host", "")).rsplit(":", 1)[-1]
        text = (json.dumps(entry["body"]).replace(f"127.0.0.1:{port}", "$PORT")
                .replace(str(root / side / "work"), "$WORK").replace(str(root / side / "home"), "$HERMES_HOME"))
        for pattern, replacement in _MASKS.get(case, ()):
            text = pattern.sub(replacement, text)
        out.append({"path": entry["path"], "authorization": entry["headers"].get("authorization"),
                    "body": _normalized(json.loads(text))})
    return out


@pytest.mark.parametrize("case", sorted(CASES))
def test_child_routing_matches_main(case: str, tmp_path: Path) -> None:
    script, config = CASES[case]
    try:
        main_out, _ = oneshot.run("main", tmp_path, "Delegate it.", script, config)
    finally:
        with contextlib.suppress(Exception):
            _stop_owners(tmp_path)
    ours_out, _ = oneshot.run("ours", tmp_path, "Delegate it.", script, config)
    main, ours = _requests(tmp_path, "main", case), _requests(tmp_path, "ours", case)
    assert [(r["path"], r["authorization"]) for r in ours] == [(r["path"], r["authorization"]) for r in main]
    for n, (theirs, mine) in enumerate(zip(main, ours, strict=True)):
        assert mine["body"] == theirs["body"], f"request {n} ({theirs['path']}) differs"
    assert ours_out == main_out
