"""The tool list `main` offers on each of its nine snapshot surfaces
(`contracts/fixtures/prompt_surface/`), built through `build_surface` with every availability
check passing (as `main`'s snapshot forces them): the wire order of tools[], and every tool a
session can reach (the listed ones plus the deferred ones behind tool_search), schema by schema.

`test_agent_prompt_surface.py` (the agent lead's) compares each listed schema; this adds what a
sorted comparison cannot see: the order the model reads, and the catalog behind the bridge."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.tools import SurfaceContext, ToolSurface, build_surface

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "contracts/fixtures/prompt_surface"
INTENDED = REPO / "contracts/intended/fixtures/prompt_surface"
MODELS = {"claude": "anthropic/claude-sonnet-4.5", "gpt": "openai/gpt-5", "gemini": "google/gemini-2.5-pro",
          "hermes": "nousresearch/hermes-4-405b"}
SURFACES = {"cli.claude": ("cli", "claude"), "cli.gpt": ("cli", "gpt"), "cli.gemini": ("cli", "gemini"),
            "cli.hermes": ("cli", "hermes"), "cli-code.claude": ("cli", "claude"),
            "desktop.claude": ("desktop", "claude"), "telegram.claude": ("telegram", "claude"),
            "discord.claude": ("discord", "claude"), "cron.claude": ("cron", "claude")}
# Tools `main` registers that this build does not carry (plugins and GUI-host tools), each with why.
NOT_CARRIED = {
    "react_to_message": "a desktop client-surface tool the desktop host injects; not built yet",
}


BRIDGE = frozenset({"tool_search", "tool_describe", "tool_call"})


def _fixture(kind: str, surface: str) -> object:
    intended = INTENDED / kind / f"{surface}.json"
    path = intended if intended.exists() else FIXTURES / kind / f"{surface}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _surface(root: Path, surface: str) -> ToolSurface:
    platform, family = SURFACES[surface]
    hermes_home = root / "home" / ".hermes"
    hermes_home.mkdir(parents=True, exist_ok=True)
    model = MODELS[family]
    (hermes_home / "config.yaml").write_text(f"model:\n  default: {model}\n  provider: openrouter\n")
    environ = {"HOME": str(root / "home"), "HERMES_HOME": str(hermes_home), "TZ": "UTC", "PATH": "/usr/bin:/bin"}
    return build_surface(SurfaceContext(
        platform=platform, model=model, provider="openrouter", oneshot=False,
        config=ConfigStore(hermes_home).load(lookup=environ.get), environ=environ, assume_available=True))


def _scrub(value: object, root: Path) -> object:
    text = json.dumps(value).replace(str(root / "home" / ".hermes"), "<HERMES_HOME>")
    return json.loads(text.replace(str(root / "home"), "<HOME>"))


# Rendered from the image provider's capabilities (edit, references, upscale), not rebuilt yet;
# tool_search's catalog quotes image_generate's first line, so it differs with it.
PENDING = frozenset({"image_generate", "tool_search"})
_DESKTOP_GUI = "the desktop host's GUI tools (desktop_ui, project, catalog toolsets) are not carried yet"


@pytest.mark.parametrize("surface", list(SURFACES))
def test_wire_bytes_equal_main(tmp_path: Path, surface: str) -> None:
    """tools[] as the model reads it (the prompt-cache prefix): order of tools and of keys."""
    wire: list[dict] = _fixture("wire", surface)  # type: ignore[assignment]
    want = [t for t in wire if t["function"]["name"] not in NOT_CARRIED]
    got: list[dict] = _scrub(list(_surface(tmp_path, surface).tools), tmp_path)  # type: ignore[assignment]
    assert [t["function"]["name"] for t in got] == [t["function"]["name"] for t in want]
    for mine, theirs in zip(got, want, strict=True):
        if theirs["function"]["name"] not in PENDING:
            assert json.dumps(mine) == json.dumps(theirs), theirs["function"]["name"]


@pytest.mark.parametrize("surface", [pytest.param(s, marks=pytest.mark.xfail(strict=True, reason=_DESKTOP_GUI))
                                     if s == "desktop.claude" else s for s in SURFACES])
def test_reachable_tools_equal_main(tmp_path: Path, surface: str) -> None:
    """Every tool a session can reach: listed in tools[] or deferred behind tool_search. Names
    first (the composition of toolsets), then each deferred schema as tool_describe serves it."""
    built = _surface(tmp_path, surface)
    reachable = {t["function"]["name"]: t["function"] for t in _fixture("reachable", surface)}  # type: ignore[union-attr]
    want = sorted(set(reachable) - set(NOT_CARRIED))
    got = sorted(({t["function"]["name"] for t in built.tools} | set(built.deferred)) - BRIDGE)
    assert got == want
    for name in sorted(built.deferred - PENDING):
        assert _scrub(built.served(name), tmp_path) == reachable[name], name


@pytest.mark.xfail(strict=True, reason="image_generate is rendered from the image provider's capabilities")
def test_image_generate_and_catalog_equal_main(tmp_path: Path) -> None:
    built = _surface(tmp_path, "cli.claude")
    reachable = {t["function"]["name"]: t["function"] for t in _fixture("reachable", "cli.claude")}  # type: ignore[union-attr]
    wire = {t["function"]["name"]: t for t in _fixture("wire", "cli.claude")}  # type: ignore[union-attr]
    assert _scrub(built.served("image_generate"), tmp_path) == reachable["image_generate"]
    search = next(t for t in built.tools if t["function"]["name"] == "tool_search")
    assert json.dumps(_scrub(search, tmp_path)) == json.dumps(wire["tool_search"])
