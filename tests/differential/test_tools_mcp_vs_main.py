"""MCP servers through `main` and through this tree: the tool names, the schemas the model sees and
the result texts, for the same real servers (`tests/integration/mcp_servers/server.py`).

`main` runs in its own environment (its `mcp` SDK, its registry and dispatch); this tree runs in
process. Both read the same `mcp_servers` entries. A difference is either a match failure or an
intended difference listed in `INTENDED` with the reason.
"""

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
from hermes.tools.mcp import Hub
from hermes.tools.registry import dispatch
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


MODES = "tools,resources,prompts,hang,crash"


def _config(python: str, url: str | None = None, modes: str = MODES) -> str:
    if url:
        return f"mcp_servers:\n  test:\n    url: {url}\n    timeout: 1\n"
    return (f"mcp_servers:\n  test:\n    command: {python}\n"
            f'    args: ["{SERVER}", "--mode", "{modes}"]\n    timeout: 1\n')


def _normalize(text: str) -> str:
    """Saved-file paths differ by home and random name; their shape must not."""
    text = re.sub(r"MEDIA:\S+/cache/images/img_[0-9a-f]{12}(\.\w+)", r"MEDIA:<home>/cache/images/img_<id>\1", text)
    text = re.sub(r"\S+/cache/documents/doc_[0-9a-f]{12}_", "<home>/cache/documents/doc_<id>_", text)
    return re.sub(r"timed out after [0-9.]+s", "timed out after <n>s", text)


def _main(root: Path, url: str | None = None, calls: list[Any] = CALLS, modes: str = MODES) -> dict[str, Any]:
    home = root / "main-home"
    home.mkdir(parents=True)
    python = str(venv() / "bin" / "python")
    (home / "config.yaml").write_text(_config(python, url, modes))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(home), "BENCH_CWD": str(root)}
    proc = subprocess.run([str(launcher()), python, "-c", DRIVER],
                          input=json.dumps({"toolsets": ["test"], "calls": calls}), capture_output=True, text=True,
                          env=env, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _ours(root: Path, url: str | None = None, calls: list[Any] = CALLS, modes: str = MODES,
          extra: str = "") -> dict[str, Any]:
    home = root / "our-home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: m\n"
                                      + _config(sys.executable, url, modes) + extra)
    environ = {**os.environ, "HERMES_HOME": str(home)}
    config = ConfigStore(home).load(lookup=environ.get)
    hub = Hub(Home.at(home), environ, cwd=str(root))
    try:
        surface = build(SurfaceContext("cli", "m", "custom", False, config, environ, mcp=hub,
                                       enabled_toolsets=("test",)))
        defs = [dict(surface.served(n) or {}) for n in sorted(surface.deferred) if n.startswith("mcp__")]
        ctx = ToolContext(home=Home.at(home), cwd=root, environ=environ, config=config, session_id="s",
                          platform="cli", state=ConversationState())
        results = [dispatch.run(ToolCall(f"c{i}", name, json.dumps(args)), surface, ctx).outcome.content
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


ARGUMENT_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("mcp__test__closed", {"levle": "error"}),
    ("mcp__test__closed", {"arguments": {"level": "x"}}),
    ("mcp__test__closed", {"level": "error"}),
    ("mcp__test__either", {}),
    ("mcp__test__either", {"a": "1", "b": "2"}),
    ("mcp__test__ranged", {"n": 9}),
    ("mcp__test__ranged", {"n": 0, "code": "abc"}),
    ("mcp__test__ranged", {"n": "3"}),
    ("tool_call", {"calls": [{"name": "mcp__test__ranged", "arguments": {"n": 9}}]}),
    ("tool_call", {"calls": [{"name": "mcp__test__ranged", "arguments": {"code": "abc"}}]}),
    ("tool_call", {"calls": [{"name": "mcp__test__either", "arguments": {}}]}),
    ("tool_call", {"calls": [{"name": "mcp__test__either", "arguments": {"a": "1"}}]}),
    ("tool_call", {"calls": [{"name": "mcp__test__closed", "arguments": {"levle": "x"}}]}),
    ("tool_call", {"calls": [{"name": "mcp__test__closed", "arguments": {"level": "x", "levle": "x"}}]}),
]


# Call index -> why this tree answers differently on purpose (contracts/intended/REASONS.md, "Arguments of a
# deferred tool called by its own name").
_BY_NAME = ("a deferred tool called by its own name is checked against its whole schema as a tool_call is; main "
            "sends it to the server unchecked")
_CLOSED_FIRST = ("an undeclared name for a schema that closes the object is refused in main's direct-call words on "
                 "every path; main's tool_call path reports the first schema error instead")
ARGUMENT_INTENDED = {3: _BY_NAME, 4: _BY_NAME, 5: _BY_NAME, 6: _BY_NAME, 12: _CLOSED_FIRST, 13: _CLOSED_FIRST}


def test_a_servers_argument_rules_hold_as_in_main(tmp_path: Path) -> None:
    """Harness items 5 and 7. A third-party schema that closes the object refuses an undeclared name before the
    server sees it, naming it (and the unwrap hint for `arguments`), as `main` does (ce029b91f8: zod/pydantic servers
    strip unknown keys, so the misspelt call came back a default success). A bridged (`tool_call`) call is checked
    against the server's own rules: its maximum is not waived (only a built-in handler clamps its own bounds) and a
    root `oneOf` the provider-safe schema drops still holds."""
    main = _main(tmp_path / "main", calls=ARGUMENT_CALLS, modes="tools,strict")
    ours = _ours(tmp_path / "ours", calls=ARGUMENT_CALLS, modes="tools,strict")
    for index, (theirs, mine, call) in enumerate(zip(main["results"], ours["results"], ARGUMENT_CALLS, strict=True)):
        if index in ARGUMENT_INTENDED:
            assert theirs != mine, f"intended difference vanished: {ARGUMENT_INTENDED[index]}"
            assert '"error"' in mine and "The tool was NOT invoked." in mine, (call, mine)
            continue
        assert mine == theirs, call
    by_name = {d["name"]: d for d in ours["defs"]}
    assert by_name["mcp__test__either"] == {d["name"]: d for d in main["defs"]}["mcp__test__either"]


def test_a_listed_servers_tools_check_arguments_as_main(tmp_path: Path) -> None:
    """Harness item 5, the path the audit found broken: with tool search off a server's tools are listed and called
    by name, never through the bridge. A closed schema refuses an undeclared name in `main`'s words before the server
    sees it; nothing else is checked here, as in `main` (the server judges its own bounds)."""
    calls = ARGUMENT_CALLS[:8]
    main = _main(tmp_path / "main", calls=calls, modes="tools,strict")
    ours = _ours(tmp_path / "ours", calls=calls, modes="tools,strict",
                 extra="tools:\n  tool_search:\n    enabled: off\n")
    for theirs, mine, call in zip(main["results"], ours["results"], calls, strict=True):
        assert mine == theirs, call
