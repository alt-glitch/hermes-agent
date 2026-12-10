"""The system prompt of each of `main`'s nine snapshot surfaces (`contracts/fixtures/prompt_surface/`),
rendered through `hermes.agent.prompt` with the inputs `main`'s snapshot pins: a throwaway home with
the bundled skills synced, the clock at 2026-01-15 12:00 UTC, no provider named (the snapshot builds
its agent from a base URL), a Linux host that is not WSL, context files skipped, no toolchain line,
every tool available (the snapshot's tool names), and a plain or a code directory as the working
directory. Tier by tier, byte for byte; where `contracts/intended/` holds the surface, against that."""
from __future__ import annotations

import json
import platform as host
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hermes.agent.prompt.build import Extras, build
from hermes.agent.prompt.types import Host, PromptInputs
from hermes.core.clock import Instant
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.skills.sync import ensure_bundled

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "contracts/fixtures/prompt_surface"
INTENDED = REPO / "contracts/intended/fixtures/prompt_surface"
MODELS = {"claude": "anthropic/claude-sonnet-4.5", "gpt": "openai/gpt-5", "gemini": "google/gemini-2.5-pro",
          "hermes": "nousresearch/hermes-4-405b"}
SURFACES = (("cli.claude", "cli", "claude", False), ("cli.gpt", "cli", "gpt", False),
            ("cli.gemini", "cli", "gemini", False), ("cli.hermes", "cli", "hermes", False),
            ("cli-code.claude", "cli", "claude", True), ("desktop.claude", "desktop", "claude", False),
            ("telegram.claude", "telegram", "claude", False), ("discord.claude", "discord", "claude", False),
            ("cron.claude", "cron", "claude", False))
FIXED_NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)
SESSION_ID = FIXED_NOW.strftime("%Y%m%d_%H%M%S") + "_prompt_surface"


def render(root: Path, platform: str, family: str, code: bool) -> str:
    user_home = root / "home"
    hermes_home = user_home / ".hermes"
    (user_home / "plain").mkdir(parents=True, exist_ok=True)
    (user_home / "code").mkdir(exist_ok=True)
    (user_home / "code" / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    hermes_home.mkdir(exist_ok=True)
    model = MODELS[family]
    (hermes_home / "config.yaml").write_text(f"model:\n  default: {model}\n  provider: openrouter\n")
    environ = {"HOME": str(user_home), "HERMES_HOME": str(hermes_home), "TZ": "UTC", "LANG": "C.UTF-8",
               "PATH": "/usr/bin:/bin"}
    home = Home.at(hermes_home)
    ensure_bundled(home, environ=environ)
    names = frozenset(json.loads((FIXTURES / "surfaces.json").read_text())[f"{_name(platform, family, code)}"]["tools"])
    inputs = PromptInputs(
        home=home, cwd=user_home / ("code" if code else "plain"), scratch=hermes_home / "cache" / "scratch",
        config=ConfigStore(hermes_home).load(lookup=environ.get), environ=environ, model=model,
        provider="", platform=platform, session_id=SESSION_ID, started=Instant(FIXED_NOW.timestamp()),
        tool_names=names, host=Host("<HOST_OS>", wsl=False, windows=False))
    snapshot = build(inputs, Extras(oneshot=False, skip_context_files=True, toolchain=""))
    text = "\n\n".join(f"===== {tier} =====\n{snapshot.tier(tier)}" for tier in ("stable", "context", "volatile"))
    return _scrub(text + "\n", user_home, hermes_home)


def _name(platform: str, family: str, code: bool) -> str:
    return next(name for name, p, f, c in SURFACES if (p, f, c) == (platform, family, code))


def _scrub(text: str, user_home: Path, hermes_home: Path) -> str:
    for raw, token in ((str(hermes_home), "<HERMES_HOME>"), (str(user_home), "<HOME>"),
                       (f"{host.system()} ({host.release()})", "<HOST_OS>")):
        text = text.replace(raw, token)
    return re.sub(r"<(?:HERMES_HOME|HOME)>[^\s\"'`]*", lambda m: m.group(0).replace("\\", "/"), text)


@pytest.mark.parametrize(("surface", "platform", "family", "code"), SURFACES, ids=[s[0] for s in SURFACES])
def test_surface_prompt_equals_main(tmp_path: Path, surface: str, platform: str, family: str, code: bool) -> None:
    got = render(tmp_path, platform, family, code)
    intended = INTENDED / "prompts" / f"{surface}.txt"
    want = (intended if intended.exists() else FIXTURES / "prompts" / f"{surface}.txt").read_text(encoding="utf-8")
    assert got == want


def surface_tools(root: Path, platform: str, family: str) -> dict[str, dict]:
    from hermes.tools import SurfaceContext, build_surface

    hermes_home = root / "home" / ".hermes"
    hermes_home.mkdir(parents=True, exist_ok=True)
    model = MODELS[family]
    (hermes_home / "config.yaml").write_text(f"model:\n  default: {model}\n  provider: openrouter\n")
    environ = {"HOME": str(root / "home"), "HERMES_HOME": str(hermes_home), "TZ": "UTC", "PATH": "/usr/bin:/bin"}
    surface = build_surface(SurfaceContext(
        platform=platform, model=model, provider="openrouter", oneshot=False,
        config=ConfigStore(hermes_home).load(lookup=environ.get), environ=environ, assume_available=True))
    tools = json.loads(json.dumps(list(surface.tools)))
    return {t["function"]["name"]: json.loads(_scrub(json.dumps(t["function"]), root / "home", hermes_home))
            for t in tools}


def _want(surface: str, name: str) -> dict:
    variant = FIXTURES / "tools" / f"{name}.{surface}.json"
    return json.loads((variant if variant.exists() else FIXTURES / "tools" / f"{name}.json").read_text())


_DESKTOP_TOOLS = pytest.mark.xfail(strict=True, reason="the desktop's client-surface tool react_to_message is "
                                   "not in this build (desktop leads)")
TOOL_SURFACES = [pytest.param(*row, id=row[0], marks=_DESKTOP_TOOLS if row[1] == "desktop" else ()) for row in SURFACES]


@pytest.mark.parametrize(("surface", "platform", "family", "code"), TOOL_SURFACES)
def test_surface_tools_equal_main(tmp_path: Path, surface: str, platform: str, family: str, code: bool) -> None:
    """Every schema but `tool_search`'s, whose catalog summarizes the deferred tools (below)."""
    got = surface_tools(tmp_path, platform, family)
    assert sorted(got) == json.loads((FIXTURES / "surfaces.json").read_text())[surface]["tools"]
    for name, schema in got.items():
        if name != "tool_search":
            assert schema == _want(surface, name), name


@pytest.mark.xfail(strict=True, reason="image_generate's description is rendered from the image model's "
                   "capabilities in main ('Generate or edit images (with reference images) ...'); the media "
                   "tools are not rebuilt yet, so the catalog line tool_search lists for it differs")
def test_tool_search_catalog_equals_main(tmp_path: Path) -> None:
    assert surface_tools(tmp_path, "cli", "claude")["tool_search"] == _want("cli.claude", "tool_search")
