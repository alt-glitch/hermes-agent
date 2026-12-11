"""Toolset resolution and `hermes tools list | enable | disable | --summary` beside `main`.

A few hundred generated config.yaml files (saved `platform_toolsets` rows as lists, list-literal strings,
garbage, empty or absent; `hermes` and `hermes-<platform>` composites; `agent.disabled_toolsets`;
`known_*_toolsets`; default-off toolsets; `context.engine`; the legacy `toolsets: [kanban]`; MCP servers
enabled, disabled, filtered, named like a built-in toolset, and `no_mcp`), each loaded by both sides
from the same file:

- for every platform `main` knows (and `acp`, and one it does not), the enabled toolset names equal
  `main`'s `_get_platform_tools` in both views (runtime, and config-editing without default MCP servers);
- `hermes tools list --platform P` prints the same text (colors off);
- `hermes tools enable|disable NAMES --platform P` prints the same text and leaves the same
  `platform_toolsets`, `known_builtin_toolsets`, `known_plugin_toolsets`, `agent.disabled_toolsets` and
  MCP `tools` filters in config.yaml;
- `hermes tools --summary` prints the same text with platform tokens set;
- every toolset of the shipped table grants the same tools as `main`'s `resolve_toolset` (static view,
  includes followed), one case per toolset.
"""

import json
import os
import random
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main

from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import parse
from hermes.tools.toolsets import Facts, Table, change, list_text, platform_error, platform_toolsets, summary_text

pytestmark = [pytest.mark.platforms("linux"), requires_main]

ORACLE = r"""
import contextlib, io, json, os, sys
from argparse import Namespace
from pathlib import Path
from hermes_cli import config as C
from hermes_cli.plugins import discover_plugins
discover_plugins()
from tools.toolsets import _get_platform_tools
from hermes_cli.tools_config_mcp import tools_disable_enable_command
from hermes_cli.tools_config import tools_command
home = Path(os.environ["HERMES_HOME"])
out = []

def run(fn, *args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args)
    return buf.getvalue()

for case in json.load(sys.stdin):
    (home / "config.yaml").write_text(case["yaml"])
    C._LOAD_CONFIG_CACHE.clear(); C._RAW_CONFIG_CACHE.clear()
    cfg = C.load_config()
    op, r = case["op"], {}
    if op == "resolve":
        r = {p: [sorted(_get_platform_tools(cfg, p)),
                 sorted(_get_platform_tools(cfg, p, include_default_mcp_servers=False))] for p in case["platforms"]}
    elif op == "list":
        r["text"] = run(tools_disable_enable_command, Namespace(tools_action="list", platform=case["platform"]))
    elif op == "summary":
        os.environ.update(case["env"])
        r["text"] = run(tools_command, Namespace(summary=True))
        for k in case["env"]:
            os.environ.pop(k)
    else:
        args = Namespace(tools_action=op, platform=case["platform"], names=case["names"])
        r["text"] = run(tools_disable_enable_command, args)
        C._LOAD_CONFIG_CACHE.clear(); C._RAW_CONFIG_CACHE.clear()
        r["saved"] = C.read_raw_config()
    out.append(r)
print(json.dumps(out))
"""

PLATFORMS = ["cli", "telegram", "discord", "slack", "whatsapp", "whatsapp_cloud", "signal", "bluebubbles", "email",
             "mattermost", "matrix", "webhook", "api_server", "cron", "a2a", "buzz", "google_chat", "irc", "line",
             "ntfy", "photon", "raft", "simplex", "sms", "teams", "acp", "nosuch"]
NAMES = ["web", "browser", "terminal", "file", "code_execution", "vision", "video", "image_gen", "video_gen",
         "x_search", "tts", "stt", "skills", "todo", "kanban", "memory", "context_engine", "session_search",
         "connections", "clarify", "delegation", "cronjob", "discord", "discord_admin", "computer_use", "a2a",
         "hermes-cli", "hermes-telegram", "hermes-discord", "hermes-acp", "hermes-api-server", "hermes-webhook",
         "hermes-gateway", "hermes-weixin", "hermes-irc", "hermes", "search", "debugging", "safe", "coding", "project",
         "desktop_ui", "onboarding", "all", "no_mcp", "srv1", "srv2", "off1", "mcp-srv1", "mcp-srv2", "mcp-ghost",
         "foo", "web_tools", "terminal_tools"]
SERVERS: dict[str, dict[str, Any]] = {
    "srv1": {"command": "npx", "args": ["srv1"]},
    "srv2": {"url": "https://example.com/mcp", "enabled": False},
    "off1": {"command": "x", "disabled": True},
    "browser": {"command": "y"},
    "gh": {"command": "gh", "tools": {"exclude": ["a", "b"]}},
    "fs": {"command": "fs", "tools": {"include": ["read"]}},
    "empty": {"command": "e", "tools": {"include": []}},
}


def _names(rng: random.Random, lo: int = 0, hi: int = 5) -> list[str]:
    return rng.sample(NAMES, rng.randint(lo, hi))


def _saved(rng: random.Random) -> Any:
    shape = rng.choice(["list", "list", "list", "literal", "empty", "garbage", "null", "composite"])
    names = _names(rng, 1, 6)
    return {"list": names, "literal": json.dumps(names).replace('"', "'"), "empty": [], "garbage": "web, terminal",
            "null": None, "composite": [rng.choice(["hermes-cli", "hermes", "hermes-discord", "hermes-telegram"]),
                                        *_names(rng, 0, 2)]}[shape]


def generate(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    config: dict[str, Any] = {}
    if rng.random() < 0.8:
        config["platform_toolsets"] = {p: _saved(rng) for p in rng.sample(PLATFORMS, rng.randint(1, 4))}
    if rng.random() < 0.5:
        disabled = _names(rng, 1, 3)
        config["agent"] = {"disabled_toolsets": rng.choice([disabled, json.dumps(disabled), disabled[0]])}
    if rng.random() < 0.2:
        config["known_plugin_toolsets"] = {p: ["a2a"] for p in rng.sample(PLATFORMS, 2)}
    if rng.random() < 0.2:
        config["known_builtin_toolsets"] = {"cli": rng.sample(NAMES[:25], 10)}
    if rng.random() < 0.25:
        config["context"] = {"engine": rng.choice(["compressor", "lcm", "", "LCM "])}
    if rng.random() < 0.2:
        config["toolsets"] = rng.choice([["kanban"], ["hermes-cli"], ["hermes-cli", "kanban"]])
    if rng.random() < 0.6:
        config["mcp_servers"] = {name: SERVERS[name] for name in rng.sample(sorted(SERVERS), rng.randint(1, 4))}
    return config


def _yaml(config: dict[str, Any]) -> str:
    return json.dumps(config, ensure_ascii=False) + "\n"  # JSON is YAML both sides read alike


def _main(home: Path, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    home.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items()
           if not k.endswith("_TOKEN") and k not in ("XAI_API_KEY", "WHATSAPP_ENABLED")}
    env.update(BENCH_HOME=str(home), BENCH_CWD=str(home.parent), NO_COLOR="1")
    done = subprocess.run([str(launcher()), "python", "-c", ORACLE], input=json.dumps(cases), capture_output=True,
                          text=True, env=env, timeout=1800, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _load(home: Path, text: str) -> dict[str, Any]:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(text)
    return dict(ConfigStore(home).load(lookup={}.get).data)


CONFIGS = 300


def test_platform_resolution_equals_main(tmp_path: Path) -> None:
    table = Table.load()
    texts = [_yaml(generate(seed)) for seed in range(CONFIGS)]
    theirs = _main(tmp_path / "main", [{"op": "resolve", "yaml": t, "platforms": PLATFORMS} for t in texts])
    diffs = []
    for seed, (text, want) in enumerate(zip(texts, theirs, strict=True)):
        config = _load(tmp_path / "ours", text)
        for platform in PLATFORMS:
            got = [sorted(platform_toolsets(table, config, platform)),
                   sorted(platform_toolsets(table, config, platform, include_default_mcp=False))]
            if got != want[platform]:
                diffs.append((seed, platform, text, got, want[platform]))
    assert not diffs, f"{len(diffs)} of {CONFIGS * len(PLATFORMS)} differ; first: {diffs[0]}"


def _ops(seed: int) -> dict[str, Any]:
    rng = random.Random(10_000 + seed)
    platform = rng.choice([*PLATFORMS[:25], "nosuch"]) if rng.random() < 0.3 else "cli"
    op = rng.choice(["list", "enable", "disable"])
    names = _names(rng, 1, 3) + (["gh:a", "srv1:t", "nope:t"][: rng.randint(0, 2)] if rng.random() < 0.3 else [])
    return {"op": op, "platform": platform, "names": names, "yaml": _yaml(generate(seed))}


def _ours(home: Path, table: Table, case: dict[str, Any]) -> dict[str, Any]:
    config = _load(home, case["yaml"])
    if (error := platform_error(table, case["platform"])) is not None:
        return {"text": error + "\n", "saved": parse((home / "config.yaml").read_text())}
    if case["op"] == "list":
        return {"text": list_text(table, config, case["platform"])}
    text = change(ConfigStore(home), table, case["platform"], case["names"], enable=case["op"] == "enable")
    return {"text": text, "saved": parse((home / "config.yaml").read_text())}


SAVED_KEYS = ("platform_toolsets", "known_builtin_toolsets", "known_plugin_toolsets")


def _written(saved: dict[str, Any]) -> dict[str, Any]:
    agent = saved.get("agent") if isinstance(saved.get("agent"), dict) else {}
    servers = saved.get("mcp_servers") if isinstance(saved.get("mcp_servers"), dict) else {}
    return {**{k: saved.get(k) for k in SAVED_KEYS}, "disabled": agent.get("disabled_toolsets"),
            "filters": {n: c.get("tools") for n, c in servers.items() if isinstance(c, dict)}}


def _text(text: str) -> str:
    """`main` reports missing MCP servers in set order (it varies per process); compare them as a set."""
    lines = text.splitlines()
    missing = sorted(line for line in lines if line.startswith("✗ MCP server "))
    rest = iter(missing)
    return "\n".join(next(rest) if line.startswith("✗ MCP server ") else line for line in lines)


def test_tools_commands_equal_main(tmp_path: Path) -> None:
    table = Table.load()
    cases = [_ops(seed) for seed in range(CONFIGS)]
    theirs = _main(tmp_path / "main", cases)
    diffs = []
    for i, (case, want) in enumerate(zip(cases, theirs, strict=True)):
        got = _ours(tmp_path / f"ours{i}", table, case)
        written = "saved" not in want or _written(got.get("saved", {})) == _written(want["saved"])
        if _text(got["text"]) != _text(want["text"]) or not written:
            diffs.append((i, case, got, want))
    assert not diffs, f"{len(diffs)} of {CONFIGS} differ; first: {diffs[0]}"


SENTINEL = {"mcp_servers": {"on1": {"command": "a"}, "on2": {"command": "b"},
                            "off1": {"command": "c", "enabled": False}},
            "platform_toolsets": {"cli": '["on1", "no_mcp"]'}}


@pytest.mark.parametrize("op", ["disable", "enable"])
def test_a_saved_list_written_as_a_string_loses_its_no_mcp_sentinel_as_in_main(tmp_path: Path, op: str) -> None:
    """The toolsets property's counterexample (overall lead, 22:00): `platform_toolsets.cli` saved as the string
    `'["on1", "no_mcp"]'`. `main` reads a list-literal string as the list (`_coerce_platform_toolsets_value`) and a
    save from `hermes tools` drops `no_mcp` ("consent to clear it"), so `on1` is on after the change; so here."""
    table, text = Table.load(), _yaml(SENTINEL)
    case = {"op": op, "platform": "cli", "names": ["browser"], "yaml": text}
    want = _main(tmp_path / "main", [case])[0]
    got = _ours(tmp_path / "ours", table, case)
    assert (_text(got["text"]), _written(got["saved"])) == (_text(want["text"]), _written(want["saved"]))
    after = _yaml(got["saved"])
    resolved = _main(tmp_path / "main2", [{"op": "resolve", "yaml": after, "platforms": ["cli"]}])[0]["cli"]
    config = _load(tmp_path / "ours2", after)
    assert [sorted(platform_toolsets(table, config, "cli")),
            sorted(platform_toolsets(table, config, "cli", include_default_mcp=False))] == resolved
    assert "on1" in resolved[1]


def test_summary_equals_main(tmp_path: Path) -> None:
    table = Table.load()
    cases = [{"op": "summary", "yaml": _yaml(generate(seed)), "env": env}
             for seed in range(40) for env in ({}, {"TELEGRAM_BOT_TOKEN": "t", "DISCORD_BOT_TOKEN": "d",
                                                     "SLACK_BOT_TOKEN": "s", "WHATSAPP_ENABLED": "1"})]
    theirs = _main(tmp_path / "main", cases)
    for case, want in zip(cases, theirs, strict=True):
        config = _load(tmp_path / "ours", case["yaml"])
        assert summary_text(table, config, case["env"].get, Facts()) == want["text"], case


MEMBERS = r"""
import json
from tools.toolsets import resolve_toolset
print(json.dumps({n: sorted(resolve_toolset(n, include_registry=False)) for n in json.loads(input())}))
"""
SHIPPED = Path(__file__).parents[2] / "src/hermes/tools/toolsets/table.json"
TOOLSETS = sorted(json.loads(SHIPPED.read_text(encoding="utf-8"))["toolsets"])


@pytest.fixture(scope="module")
def main_members(tmp_path_factory: pytest.TempPathFactory) -> dict[str, list[str]]:
    home = tmp_path_factory.mktemp("members")
    env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(home)}
    done = subprocess.run([str(launcher()), "python", "-c", MEMBERS], input=json.dumps(TOOLSETS), capture_output=True,
                          text=True, env=env, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("name", TOOLSETS)
def test_toolset_grants_main_s_tools(name: str, main_members: dict[str, list[str]]) -> None:
    assert sorted(Table.load().resolve(name, static=True)) == main_members[name]
