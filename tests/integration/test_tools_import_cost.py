"""Start-up: importing the tools package, or the parts the command line reads before a session opens
(skills, toolsets), must not load the model layer or the dispatcher.

The cli lead measured bare `hermes` to first prompt 15 ms over its 250 ms budget because
`import hermes.tools.knowledge.skills` ran the package root, which imported `dispatch` and through it all of
`hermes.model` (57 ms). The root now resolves its names on first use. This checks the modules a
fresh interpreter holds after each import, which a loaded machine cannot move, rather than timing it.
"""

import json
import subprocess
import sys

import pytest

HEAVY = ("hermes.model", "hermes.tools.registry.dispatch", "hermes.tools.registry.surface", "hermes.agent")


def _loaded_after(statement: str) -> set[str]:
    probe = f"import sys, json\n{statement}\nprint(json.dumps(sorted(sys.modules)))"
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=60)
    return set(json.loads(out.stdout))


@pytest.mark.parametrize("statement", [
    "import hermes.tools",
    "import hermes.tools.knowledge.skills",
    "import hermes.tools.toolsets",
    "import hermes.tools.registry.types",
    "from hermes.tools import ToolContext, Approval",
])
def test_light_imports_leave_the_model_layer_alone(statement: str) -> None:
    loaded = _loaded_after(statement)
    assert not {m for m in loaded for h in HEAVY if m == h or m.startswith(h + ".")}, statement


SDK = ("mcp", "anyio", "httpx2", "pydantic", "starlette")


@pytest.mark.parametrize("statement", [
    "import hermes.tools.mcp",
    "import hermes.tools.mcp.hub",
    "from hermes.tools.mcp import Hub, shared, screen",
    "import hermes.tools.mcp.commands, hermes.tools.mcp.manage",
])
def test_the_mcp_package_loads_the_sdk_only_to_connect(statement: str) -> None:
    """The `mcp` SDK (about half a second to import) loads when the first server connects, never with the
    package: a profile without MCP servers, `hermes mcp list`, and a surface built from the schema cache
    do not pay for it."""
    loaded = _loaded_after(statement)
    assert not {m for m in loaded for h in SDK if m == h or m.startswith(h + ".")}, statement


def test_every_root_name_still_resolves() -> None:
    import hermes.tools as tools

    for name in tools.__all__:
        assert getattr(tools, name) is not None, name
