"""The ByteRover memory provider across the upgrade, against `main`: a profile `main` moved onto the catalog plugin
(`<profile>/plugins/byterover`, the previous plugin API, at its catalog pin) runs one `hermes -z` turn through
`main` and through this tree, where the shipped port stands in for that folder. A stand-in `brv` (where the brv
installer puts it, `~/.brv-cli/bin/brv`) records each call and answers a query.

Both sides must: put ByteRover's block in the system prompt, run `brv query` before the model call and hand its
answer to the model as recalled context (inside each build's own recall envelope), answer the model's
`brv_query` tool call alike, curate the finished turn (`brv curate`), and run every call in
`<profile>/byterover/`. `memory.byterover.auto_extract: false` stops the curation on both. The previous-API
folder is the catalog's code (`HERMES_LABS_PLUGINS`, a checkout of NousResearch/hermes-labs-plugins at the
catalog's pin); the test is skipped without it.
"""

import json
import os
import shutil
from pathlib import Path

import pytest
from tests.differential import oneshot

LABS = Path(os.environ.get("HERMES_LABS_PLUGINS", "/home/dev/workspaces/_refs/tmp/plugins-v1/upstream/labs"))
pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (LABS / "byterover" / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-labs-plugins (HERMES_LABS_PLUGINS)")]

BRV = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["BRV_LOG"], "a") as log:
    log.write(json.dumps({"args": sys.argv[1:], "cwd": os.getcwd()}) + "\\n")
if sys.argv[1:2] == ["query"]:
    print("The user prefers tabs over spaces; the project uses Python 3.14.")
elif sys.argv[1:2] == ["status"]:
    print("brv 1.0.0 (stand-in)")
"""
QUESTION = "What indentation style does this project use?"
STEPS = [{"tool_calls": [{"name": "brv_query", "arguments": {"query": "indentation style"}}]},
         {"text": "Tabs, from what ByteRover remembers."}]


def _run(tmp_path: Path, side: str, config: str, monkeypatch: pytest.MonkeyPatch) -> tuple[list[dict], list[dict]]:
    root = tmp_path / side
    user = root / "user"
    (user / ".brv-cli" / "bin").mkdir(parents=True)
    brv = user / ".brv-cli" / "bin" / "brv"
    brv.write_text(BRV)
    brv.chmod(0o755)
    log = root / "brv.jsonl"
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setenv("BRV_LOG", str(log))

    def prepare(work: Path) -> None:
        shutil.copytree(LABS / "byterover", work.parent / "home" / "plugins" / "byterover",
                        ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache"))

    code, _out, requests = oneshot.invoke(side, tmp_path, QUESTION, STEPS, config, prepare)
    assert code == 0, side
    home = str((root / "home").resolve())
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    for call in calls:
        call["cwd"] = call["cwd"].replace(home, "$HERMES_HOME")
    return calls, requests


CONFIG = "plugins:\n  enabled: [byterover]\nmemory:\n  provider: byterover\n"


def _system(requests: list[dict]) -> str:
    return next(m["content"] for m in requests[0]["messages"] if m["role"] == "system")


def _user(requests: list[dict]) -> str:
    return [m for m in requests[0]["messages"] if m["role"] == "user"][-1]["content"]


def _tool(requests: list[dict]) -> str:
    return next(m["content"] for r in requests for m in r["messages"] if m["role"] == "tool")


def test_a_home_on_the_catalog_plugin_keeps_its_byterover_memory(tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {side: _run(tmp_path, side, CONFIG, monkeypatch) for side in ("main", "ours")}
    calls, requests = seen["main"]
    assert [c["args"][0] for c in calls] == ["query", "query", "curate"]
    assert all(c["cwd"] == "$HERMES_HOME/byterover" for c in calls)
    assert "# ByteRover Memory" in _system(requests)
    assert "tabs over spaces" in _user(requests)
    ours_calls, ours_requests = seen["ours"]
    assert ours_calls == calls
    block = _system(requests)[_system(requests).index("# ByteRover Memory"):].split("\n\n")[0]
    assert block in _system(ours_requests)
    # The recall's envelope is this build's notice, not `main`'s <memory-context> fence (agent/memory.py); what
    # ByteRover recalled, and the question before it, are the same.
    recalled = "## ByteRover Context\nThe user prefers tabs over spaces; the project uses Python 3.14."
    assert recalled in _user(requests) and recalled in _user(ours_requests)
    assert _user(ours_requests).startswith(QUESTION) and _user(requests).startswith(QUESTION)
    assert json.loads(_tool(ours_requests)) == json.loads(_tool(requests))


def test_auto_extract_off_curates_nothing_on_either_side(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = CONFIG + "  byterover:\n    auto_extract: false\n"
    for side in ("main", "ours"):
        calls, _ = _run(tmp_path, side, config, monkeypatch)
        assert [c["args"][0] for c in calls] == ["query", "query"], side
