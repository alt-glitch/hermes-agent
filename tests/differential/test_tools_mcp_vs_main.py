"""MCP servers through `main` and through this tree: the tool names, the schemas the model sees and
the result texts, for the same real servers (`tests/integration/mcp_servers/server.py`).

`main` runs in its own environment (its `mcp` SDK, its registry and dispatch); this tree runs in
process. Both read the same `mcp_servers` entries. A difference is either a match failure or an
intended difference listed in `INTENDED` with the reason.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools.registry import dispatch
from hermes.tools.mcp import Hub
from hermes.tools.registry.surface import build
from hermes.tools.registry.types import ConversationState, SurfaceContext, ToolContext

pytestmark = [pytest.mark.platforms("linux"), requires_main]

SERVER = Path(__file__).resolve().parents[1] / "integration" / "mcp_servers" / "server.py"

DRIVER = r"""
import json, os, sys
payload = json.load(sys.stdin)
from tools.mcp.manager import discover_mcp_tools
discover_mcp_tools()
from tools.schemas import get_tool_definitions
from tools.schema_sanitizer import sanitize_tool_schemas
defs = get_tool_definitions(enabled_toolsets=payload["toolsets"], quiet_mode=True, skip_tool_search_assembly=True)
mcp = [d["function"] for d in sanitize_tool_schemas(defs) if d["function"]["name"].startswith("mcp__")]
from tools.calls import handle_function_call
results = [handle_function_call(name, args) for name, args in payload["calls"]]
print(json.dumps({"defs": mcp, "results": results}))
sys.stdout.flush()
os._exit(0)
"""

CALLS: list[tuple[str, dict[str, Any]]] = [
    ("mcp__test__echo", {"text": "hi"}),
    ("mcp__test__add", {"a": 2, "b": None}),
    ("mcp__test__add", {"a": "3", "b": "4"}),
    ("mcp__test__odd_keys", {"_type": "x", "a_b": "y"}),
    ("mcp__test__odd_keys", {"_type": "x", "cfg": {"bad_key": "v"}}),
    ("mcp__test__pick", {"colour": "red"}),
    ("mcp__test__fail", {}),
    ("mcp__test__structured", {}),
    ("mcp__test__image", {}),
    ("mcp__test__Has_Dash_tool", {}),
    ("mcp__test__list_resources", {}),
    ("mcp__test__read_resource", {"uri": "file:///notes.txt"}),
    ("mcp__test__read_resource", {"uri": "mem://blob"}),
    ("mcp__test__list_prompts", {}),
    ("mcp__test__get_prompt", {"name": "greet", "arguments": {"who": "Ann"}}),
    ("mcp__test__hang", {}),
    ("mcp__test__crash", {}),
    ("mcp__test__echo", {"text": "after the crash"}),
]

# Call index -> why this tree answers differently on purpose.
INTENDED = {
    4: "TS07: main renames `bad key` inside an anyOf branch for the model but never maps it back, so the "
       "server receives `bad_key`; this tree sends the server's own key.",
}


def _config(python: str, url: str | None = None) -> str:
    if url:
        return f"mcp_servers:\n  test:\n    url: {url}\n    timeout: 1\n"
    return (f"mcp_servers:\n  test:\n    command: {python}\n"
            f'    args: ["{SERVER}", "--mode", "tools,resources,prompts,hang,crash"]\n    timeout: 1\n')


def _normalize(text: str) -> str:
    """Saved-file paths differ by home and random name; their shape must not."""
    text = re.sub(r"MEDIA:\S+/cache/images/img_[0-9a-f]{12}(\.\w+)", r"MEDIA:<home>/cache/images/img_<id>\1", text)
    text = re.sub(r"\S+/cache/documents/doc_[0-9a-f]{12}_", "<home>/cache/documents/doc_<id>_", text)
    return re.sub(r"timed out after [0-9.]+s", "timed out after <n>s", text)


def _main(root: Path, url: str | None = None, calls: list[Any] = CALLS) -> dict[str, Any]:
    home = root / "main-home"
    home.mkdir(parents=True)
    python = str(venv() / "bin" / "python")
    (home / "config.yaml").write_text(_config(python, url))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(home), "BENCH_CWD": str(root)}
    proc = subprocess.run([str(launcher()), python, "-c", DRIVER],
                          input=json.dumps({"toolsets": ["test"], "calls": calls}), capture_output=True, text=True,
                          env=env, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _ours(root: Path, url: str | None = None, calls: list[Any] = CALLS) -> dict[str, Any]:
    home = root / "our-home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: m\n" + _config(sys.executable, url))
    environ = {**os.environ, "HERMES_HOME": str(home)}
    config = ConfigStore(home).load(lookup=environ.get)
    hub = Hub(Home.at(home), environ, cwd=str(root))
    try:
        surface = build(SurfaceContext("cli", "m", "custom", False, config, environ, mcp=hub,
                                       enabled_toolsets=("test",)))
        defs = [dict(surface.served(n) or {}) for n in sorted(surface.deferred) if n.startswith("mcp__")]
        ctx = ToolContext(home=Home.at(home), cwd=root, environ=environ, config=config, session_id="s",
                          platform="cli", state=ConversationState())
        results = [dispatch.run(ToolCall(f"c{i}", name, json.dumps(args)), surface, ctx).content
                   for i, (name, args) in enumerate(calls)]
    finally:
        hub.close()
    return {"defs": defs, "results": results}


@pytest.fixture(scope="module")
def both(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], dict[str, Any]]:
    root = tmp_path_factory.mktemp("mcp-diff")
    return _main(root), _ours(root)


def test_tool_names_and_schemas_match(both: tuple[dict[str, Any], dict[str, Any]]) -> None:
    main, ours = both
    assert [d["name"] for d in ours["defs"]] == sorted(d["name"] for d in main["defs"])
    by_name = {d["name"]: d for d in main["defs"]}
    for ours_def in ours["defs"]:
        assert ours_def == by_name[ours_def["name"]], ours_def["name"]


@pytest.mark.parametrize("index", range(len(CALLS)))
def test_result_texts_match(both: tuple[dict[str, Any], dict[str, Any]], index: int) -> None:
    main, ours = both
    theirs, mine = _normalize(main["results"][index]), _normalize(ours["results"][index])
    if index in INTENDED:
        assert theirs != mine, f"intended difference vanished: {INTENDED[index]}"
        return
    assert mine == theirs, CALLS[index]


HTTP_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("mcp__test__echo", {"text": "over http"}),
    ("mcp__test__structured", {}),
    ("mcp__test__fail", {}),
    ("mcp__test__list_resources", {}),
    ("mcp__test__forget", {}),
    ("mcp__test__echo", {"text": "after the session expired"}),
    ("mcp__test__forget", {}),
    ("mcp__test__add", {"a": 1}),
]


def test_streamable_http_server_through_both(tmp_path: Path) -> None:
    """The same server over Streamable HTTP: names, schemas and results, including a session the
    server forgot (a read-only tool is retried, a write is reported uncertain)."""
    import socket

    results = []
    for side in (_main, _ours):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        proc = subprocess.Popen([sys.executable, str(SERVER), "--mode", "tools,resources", "--http", str(port)],
                                stdout=subprocess.PIPE, text=True)
        try:
            assert proc.stdout is not None and proc.stdout.readline().startswith("listening")
            results.append(side(tmp_path / side.__name__, f"http://127.0.0.1:{port}/mcp", HTTP_CALLS))
        finally:
            proc.kill()
            proc.wait()
    main, ours = results
    assert [d["name"] for d in ours["defs"]] == sorted(d["name"] for d in main["defs"])
    for theirs, mine, call in zip(main["results"], ours["results"], HTTP_CALLS, strict=True):
        assert mine == theirs, call
