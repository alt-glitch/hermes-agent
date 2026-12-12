"""`hermes status` and `hermes doctor` properties.

READ-SURFACE-DIVERGENCE (notes/bugclasses/config-auth-providers.md): a read-only surface reports
exactly what the runtime resolver would do and leaves the home byte-identical. For any config,
home `.env` and launch environment: the route `status` reads equals the route `Session.open`
resolves (or both fail the same way), its Model and Provider lines name that route, and running
`hermes status` (any form), `hermes doctor` or `hermes dump` creates, changes and removes nothing under the home
or the user's home directory.

The route comparison calls `status.turn_view` directly, so homes whose other lines this build
cannot state (exit 69) still check the route.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.agent.session import SessionOptions
from hermes.agent.setup import setup
from hermes.cli.commands import status
from hermes.cli.context import NotBuilt
from hermes.core.home import Home
from hermes.model import Route, RouteError
from hermes.tools import NoProvisioner

NEW = Path(sys.executable).parent / "hermes"
URLS = ["https://api.deepseek.com/v1", "http://127.0.0.1:9/v1", "https://openrouter.ai/api/v1",
        "https://api.openai.com/v1", "https://llm.example.org/v1", "${BASE}", ""]
PROVIDERS = [None, "custom", " Custom ", "auto", "openrouter", "local", 2070]
KEYS = ["DEEPSEEK_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "EXAMPLE_API_KEY", "OPENAI_BASE_URL", "BASE"]
VALUES = ["sk-a", "sk-b", "https://api.deepseek.com/v1", "http://127.0.0.1:9/v1", "${OPENAI_API_KEY}", ""]


def _yaml(value: object) -> str:
    return "null" if value is None else str(value) if isinstance(value, int) else f"'{value}'"


@st.composite
def homes(draw: st.DrawFn) -> tuple[str, str, dict[str, str]]:
    """(config.yaml text, .env text, launch environment)."""
    fields = {"provider": draw(st.sampled_from(PROVIDERS)), "default": draw(st.sampled_from([None, "m1", " m2 "])),
              "model": draw(st.sampled_from([None, "m3"])), "base_url": draw(st.sampled_from([None, *URLS])),
              "api_key": draw(st.sampled_from([None, "sk-literal", "${DEEPSEEK_API_KEY}"]))}
    lines = [f"  {k}: {_yaml(v)}" for k, v in fields.items() if v is not None]
    shape = draw(st.sampled_from(["dict", "dict", "string", "none"]))
    config = {"dict": "model:\n" + "\n".join(lines) + "\n" if lines else "model: {}\n",
              "string": "model: m4\n", "none": ""}[shape]
    effort = draw(st.sampled_from([None, "high", "none", "max", "bogus"]))
    config += f"agent:\n  reasoning_effort: {effort}\n" if effort else ""
    pairs = st.tuples(st.sampled_from(KEYS), st.sampled_from(VALUES))
    dotenv = "".join(f"{k}={v}\n" for k, v in draw(st.lists(pairs, max_size=4)))
    environ = dict(draw(st.lists(pairs, max_size=3)))
    return config, dotenv, environ


def _write(root: Path, config: str, dotenv: str) -> Path:
    home = root / "h"
    home.mkdir()
    (root / "u").mkdir()
    if config:
        (home / "config.yaml").write_text(config)
    if dotenv:
        (home / ".env").write_text(dotenv)
    return home


def _turn(home: Path, environ: dict[str, str]) -> tuple[str, object]:
    """What `Session.open` resolves, on a copy (opening also creates the session store)."""
    copy = home.parent / "turn-copy"
    shutil.copytree(home, copy)
    try:
        route = setup(Home.at(copy), environ, SessionOptions(), NoProvisioner()).route
    except RouteError as failure:
        return "fails", (failure.problem, str(failure))
    except ValueError as refused:
        return "refused", str(refused)
    finally:
        shutil.rmtree(copy)
    return "route", route


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@example(("model:\n  provider: custom\n  default: m1\n  base_url: https://api.deepseek.com/v1\n",
          "DEEPSEEK_API_KEY=sk-a\n", {}))
@example(("model:\n  provider: custom\n  default: m1\n  base_url: ${BASE}\n", "BASE=http://127.0.0.1:9/v1\n",
          {"BASE": "https://api.deepseek.com/v1"}))
@example(("model:\n  provider: custom\n  model: m3\n  base_url: ${BASE}\n", "", {}))
@given(homes())
def test_status_reads_the_route_a_turn_resolves(case: tuple[str, str, dict[str, str]]) -> None:
    config, dotenv, environ = case
    with tempfile.TemporaryDirectory() as tmp:
        home = _write(Path(tmp), config, dotenv)
        kind, turn = _turn(home, environ)
        if kind == "refused":
            with pytest.raises(NotBuilt):
                status.turn_view(Home.at(home), environ)
            return
        view = status.turn_view(Home.at(home), environ)
        if kind == "route":
            assert isinstance(turn, Route)
            assert view.route == turn
            assert status.model_line(view) == turn.model
            assert status.provider_line(view, Home.at(home)) == _label(turn, view)
        else:
            assert view.failure is not None
            assert (view.failure.problem, str(view.failure)) == turn


def _label(route: Route, view: status.TurnView) -> str:
    """main's name for the route's provider (an OpenRouter route over a configured base URL is a
    custom endpoint, as main labels it)."""
    section = view.config.get("model")
    base_url = section.get("base_url") if isinstance(section, dict) else None
    custom = route.provider == "openrouter" and (
        (isinstance(base_url, str) and base_url.strip()) or view.environ.get("OPENAI_BASE_URL"))
    return status.provider_label("custom" if custom else route.provider)


def _tree(*roots: Path) -> dict[str, bytes | None]:
    """Every path under *roots*, with a file's bytes (None for a directory). Left out: the kernel's copy of
    the last config.yaml that parsed (`backups/config/config.yaml.good.<time>`), which every read of a new
    content keeps, as `main` does (de2d6a1b93): it is the config's safety net, not the command writing."""
    found: dict[str, bytes | None] = {}
    for root in roots:
        for dirpath, dirs, files in os.walk(root):
            for name in dirs:
                found[os.path.join(dirpath, name)] = None
            for name in files:
                found[os.path.join(dirpath, name)] = Path(dirpath, name).read_bytes()
    return {path: data for path, data in found.items()
            if not re.search(r"/backups(/config(/config\.yaml\.good\.[0-9-]+)?)?$", path)}


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@example(("model:\n  provider: custom\n  default: m1\n  base_url: http://127.0.0.1:9/v1\n", "", {}), "status")
@given(homes(), st.sampled_from(["status", "status --full", "status --deep", "--ignore-user-config status", "dump",
                                 "dump --show-keys"]))
def test_status_writes_nothing(case: tuple[str, str, dict[str, str]], argv: str) -> None:
    config, dotenv, environ = case
    with tempfile.TemporaryDirectory() as tmp:
        home = _write(Path(tmp), config, dotenv)
        before = _tree(Path(tmp))
        env = {**environ, "HERMES_HOME": str(home), "HOME": str(Path(tmp) / "u"), "PATH": "/usr/bin:/bin",
               "NO_COLOR": "1", "TERM": "dumb", "XDG_CACHE_HOME": str(Path(tmp) / "u" / ".cache")}
        if argv == "status --deep":
            env.update(HTTPS_PROXY="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9")
        done = subprocess.run([str(NEW), *argv.split()], env=env, cwd=tmp, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60, check=False)
        assert done.returncode in (0, 69), done.stderr
        assert _tree(Path(tmp)) == before


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@example(("model:\n  provider: custom\n  default: m1\n  base_url: http://127.0.0.1:9/v1\n", "", {}))
@example(("", "OPENROUTER_API_KEY=sk-a\n", {}))
@given(homes())
def test_doctor_writes_nothing(case: tuple[str, str, dict[str, str]]) -> None:
    """The probes go to a closed local proxy, and PATH holds no tool that keeps its own state."""
    config, dotenv, environ = case
    with tempfile.TemporaryDirectory() as tmp:
        home = _write(Path(tmp), config, dotenv)
        (Path(tmp) / "bin").mkdir()
        before = _tree(Path(tmp))
        proxy = "http://127.0.0.1:9"
        env = {**environ, "HERMES_HOME": str(home), "HOME": str(Path(tmp) / "u"), "PATH": str(Path(tmp) / "bin"),
               "NO_COLOR": "1", "TERM": "dumb", "HTTPS_PROXY": proxy, "HTTP_PROXY": proxy}
        done = subprocess.run([str(NEW), "doctor"], env=env, cwd=tmp, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)
        assert done.returncode in (0, 1, 69), done.stderr
        assert _tree(Path(tmp)) == before
