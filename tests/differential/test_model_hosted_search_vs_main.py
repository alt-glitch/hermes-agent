"""Harness 15: on the Codex Responses route, `web.search_backend: openai-native` (or `web.backend`) swaps the client
`web_search` 1:1 for OpenAI's server-side search, `{"type": "web_search"}` last, as `main` does
(agent/transports/codex.py `_alias_wire_tools`); any other setting keeps the client tool, and no other route ever gets
the built-in. The decision is made once with the conversation's tools (`ToolSurface.hosted`, pinned with them) and
the Responses wire renders it. Compared with `main`'s own function under a home with the same config (its web
plugins loaded, as a session loads them). Before, the openai-native backend failed every search."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from tests.differential import oneshot

from hermes.core.config.store import ConfigStore
from hermes.model import RouteRequest, resolve
from hermes.model.wire.responses import wire_tools
from hermes.tools.registry.surface import hosted
from hermes.tools.registry.types import SurfaceContext

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
NAMES = ["read_file", "web_search", "tool_search", "terminal", "web_extract"]
MAIN = """
import json, sys
sys.path.insert(0, sys.argv[1])
from hermes_cli.plugins import discover_plugins
discover_plugins()
from agent.transports.codex import _alias_wire_tools
tools = [{"type": "function", "name": n, "description": "", "strict": False, "parameters": {"type": "object"}}
         for n in json.loads(sys.argv[2])]
out, _aliases = _alias_wire_tools(tools, {"is_codex_backend": True,
                                          "base_url": "https://chatgpt.com/backend-api/codex"}, False, True)
print(json.dumps([[t.get("type"), t.get("name")] for t in out]))
"""
CASES = {"search-native": "web:\n  search_backend: openai-native\n",
         "shared-native": "web:\n  backend: openai-native\n",
         "firecrawl": "web:\n  search_backend: firecrawl\n",
         "pinned-over-shared": "web:\n  backend: openai-native\n  search_backend: firecrawl\n",
         "unset": ""}


def _theirs(home: Path, script: Path, names: list[str]) -> list[list[str | None]]:
    done = subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(script), str(CHECKOUT),
                           json.dumps(names)], env=dict(os.environ, BENCH_HOME=str(home), HERMES_HOME=str(home)),
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(home: Path, provider: str, names: list[str]) -> list[list[str | None]]:
    config = ConfigStore(home).load(lookup={}.get)
    context = SurfaceContext("cli", "gpt-5.5", provider, False, config, {"HERMES_HOME": str(home)})
    route = resolve(RouteRequest(provider=provider, model="gpt-5.5", api_key="k"), {})
    tools = [{"type": "function", "function": {"name": n, "description": "", "parameters": {"type": "object"}}}
             for n in names]
    sent, _aliases = wire_tools(route, tools, hosted(context, frozenset(names)))
    return [[t.get("type"), t.get("name")] for t in sent]


@pytest.mark.parametrize("case", sorted(CASES))
def test_codex_swaps_web_search_as_main_does(tmp_path: Path, case: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("model:\n  provider: openai-codex\n  default: gpt-5.5\n" + CASES[case])
    script = tmp_path / "main_swap.py"
    script.write_text(MAIN)
    for names in (NAMES, [n for n in NAMES if n != "web_search"]):
        assert _ours(home, "openai-codex", names) == _theirs(home, script, names), names
    native = case.endswith("native")
    assert (["web_search", None] in _ours(home, "openai-codex", NAMES)) is native
    assert ["web_search", None] not in _ours(home, "openai-api", NAMES)   # no other route gets the built-in
