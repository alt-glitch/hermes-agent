"""`hermes tools enable|disable` against `main` on generated homes.

Each seed builds a home (a config.yaml with or without `platform_toolsets`, `mcp_servers`,
`agent.disabled_toolsets`) and a short sequence of `tools enable|disable NAME... [--platform P]` with
known, unknown, platform-scoped and `server:tool` names, each followed by `tools list`. Both trees run
the sequence on their own copy; after every command the exit code, stdout, stderr and the data
config.yaml holds must agree (as data: the kernel splices only what changed, `main` rewrote the file).

Left out: `_config_version`, which `main` stamps on every save and the rewrite leaves as it was
(REASONS.md, `config set`); plugin toolsets (no plugins in these homes).
"""

import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from main_tree import hermes, launcher, requires_main

from hermes.core.config.yaml import YamlError, parse

pytestmark = requires_main
NEW = Path(sys.executable).parent / "hermes"
REPO = Path(__file__).resolve().parents[2]

CONFIGS = [
    "",
    "model: m\n",
    "platform_toolsets:\n  cli: [web, terminal, file]\n",
    "platform_toolsets:\n  cli: [hermes-cli]\n  telegram: [web]\n",
    "mcp_servers:\n  gh:\n    command: gh-mcp\n  fs:\n    command: fs\n    tools:\n      exclude: [rm]\n",
    "agent:\n  disabled_toolsets: [browser]\nplatform_toolsets:\n  discord: [web, vision]\n",
]
NAMES = ["web", "terminal", "browser", "vision", "memory", "todo", "image_gen", "nope", "rl", "gh:create_issue",
         "fs:rm", "missing:tool", "homeassistant", "discord", "cronjob", "skills", "tts"]
PLATFORMS = [None, None, "cli", "telegram", "discord", "slack", "nowhere"]


def build(seed: int) -> tuple[str, list[list[str]]]:
    rng = random.Random(seed)
    steps: list[list[str]] = []
    for _ in range(rng.randint(1, 3)):
        argv = ["tools", rng.choice(["enable", "disable"]), *rng.sample(NAMES, rng.randint(1, 3))]
        platform = rng.choice(PLATFORMS)
        if platform:
            argv += ["--platform", platform]
        steps += [argv, ["tools", "list", *(["--platform", platform] if platform else [])]]
    return rng.choice(CONFIGS), steps


def run(side: str, home: Path, argv: list[str]) -> tuple[int, str, str, object]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "acct"), "HERMES_HOME": str(home), "NO_COLOR": "1",
           "TERM": "dumb", "COLUMNS": "100", "LC_ALL": "C.UTF-8", "BENCH_HOME": str(home)}
    prefix = [str(launcher()), str(hermes())] if side == "main" else [str(NEW)]
    done = subprocess.run([*prefix, *argv], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=120, cwd=REPO if side == "new" else None)
    text = (home / "config.yaml").read_text() if (home / "config.yaml").exists() else None
    try:
        data: object = parse(text) if text is not None else None
    except YamlError:
        data = text
    if isinstance(data, dict):
        data.pop("_config_version", None)
    return done.returncode, _settled(done.stdout.replace(str(home), "$H")), done.stderr.replace(str(home), "$H"), data


def _settled(out: str) -> str:
    """`main` names missing MCP servers in a set's order (string hashing: differs per process); compared sorted."""
    lines = out.splitlines(keepends=True)
    missing = sorted(line for line in lines if line.startswith("✗ MCP server '"))
    rest = iter(missing)
    return "".join(next(rest) if line.startswith("✗ MCP server '") else line for line in lines)


def differences(seed: int, scratch: Path) -> list[str]:
    config, steps = build(seed)
    found: list[str] = []
    homes = {}
    for side in ("main", "new"):
        home = scratch / str(seed) / side / "home"
        home.mkdir(parents=True)
        (home / "config.yaml").write_text(config)
        homes[side] = home
    for argv in steps:
        theirs, ours = run("main", homes["main"], argv), run("new", homes["new"], argv)
        if theirs != ours:
            found.append(f"seed {seed} {' '.join(argv)}\n  main: {theirs!r}\n  new:  {ours!r}")
            break
    return found


@pytest.mark.parametrize("block", range(4))
def test_tools_enable_disable_match_main(block: int, tmp_path: Path) -> None:
    seeds = range(block * 10, block * 10 + 10)
    with ThreadPoolExecutor(4) as pool:
        found = [d for ds in pool.map(lambda s: differences(s, tmp_path), seeds) for d in ds]
    assert not found, "\n".join(found[:3])
