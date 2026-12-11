"""`hermes config set` / `unset` / `check` against `main` on generated homes.

Each seed builds a home (a config.yaml with comments, sections, lists and dotted keys; a `.env`)
and a sequence of commands. Both trees run the sequence on their own copy; after every command the
exit code, stdout, stderr, `.env` and the data config.yaml holds must agree.

For an older stamped home we also check the one-time upgrade notice and its exact backup.
Intended differences, kept out of the generated inputs or normalized: a write otherwise leaves
`_config_version` as it was (`main` stamped the latest without running the steps between); text
and credential fields store the text typed (`main` read `off`, `null`, `[a, b]` there as YAML);
config.yaml is compared as data (`main` rewrote the whole file; the kernel splices only what
changed, so comments and spelling survive); a number typed with a spelling that is not its
canonical one (`0012`, `1e3`) stays text; a literal
credential under `platforms.<name>` goes to `.env` like every other credential.
"""

import os
import random
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from main_tree import hermes, launcher, requires_main

from hermes.core.config.schema import CONFIG_VERSION
from hermes.core.config.yaml import YamlError, parse

pytestmark = requires_main
NEW = Path(sys.executable).parent / "hermes"
REPO = Path(__file__).resolve().parents[2]

CONFIGS = [
    "",
    "# only a comment\n",
    "# top comment\nmodel:\n  default: gpt-4o  # inline\n"
    "  provider: openrouter\nunknown_root: keep\n",
    "model: claude-x\ndisplay:\n  skin: ares\n  streaming: true\nterminal:\n  backend: local\n",
    "providers:\n  my.host:\n    base_url: http://x\nmodels:\n  grok-4.5:\n    ctx: 1\n"
    "custom_providers:\n- name: a\n  base_url: http://y\n",
    "agent:\n  max_turns: 40\n  disabled_toolsets: [web]\ncompression:\n  threshold: 0.5\n",
    "_config_version: 30\nmodel:\n  default: m\n",
    "display:\n  platforms:\n    telegram:\n      streaming: false\n"
    "gateway:\n  platforms:\n    telegram:\n      reply: x\n",
]
# `model.api_base` is left out: over an existing `model.base_url`, `main` dropped the value it was given.
KEYS = [
    "model",
    "model.default",
    "model.provider",
    "model.api_key",
    "display",
    "display.skin",
    "display.streaming",
    "terminal.backend",
    "terminal.timeout",
    "terminal.cwd",
    "agent.max_turns",
    "agent.disabled_toolsets",
    "compression.threshold",
    "approvals.mode",
    "unknown_root",
    "custom_thing",
    "foo.bar",
    "gateway.discord.require_mention",
    "plugins.enabled",
    "fallback_providers",
    "providers.my.host.api_key",
    "providers.other.api_key",
    "models.grok-4.5.ctx",
    "models.grok-4.b",
    "custom_providers.0.name",
    "platforms.telegram.streaming",
    "gateway.platforms.telegram.reply",
    "OPENROUTER_API_KEY",
    "discord_home_channel",
    "TELEGRAM_HOME_CHANNEL",
    "PATH",
    "HERMES_YOLO_MODE",
    "auxiliary.vision.api_key",
    "delegation.api_key",
    "agent..x",
    " spaced",
    "skills.disabled",
    "timezone",
]
VALUES = [
    "x",
    "true",
    "off",
    "null",
    "42",
    "0.75",
    "docker",
    "[a, b]",
    "{a: 1}",
    "[unclosed",
    "sk-abcdefghijklmnop",
    "${MY_REF}",
    "",
    "  padded  ",
    "gpt-5",
    "~/work",
    "web",
]
# Text and credential fields store the text typed (the kernel's schema), where `main` read YAML words and
# literals into booleans, nulls and lists; `.env` writes `${...}` as literal text.
_TEXT_KEYS = frozenset(
    {
        "model.default",
        "model.provider",
        "model.api_key",
        "model.api_base",
        "providers.my.host.api_key",
        "providers.other.api_key",
        "auxiliary.vision.api_key",
        "delegation.api_key",
    }
)
_WORDS = frozenset({"true", "off", "null", "[a, b]", "{a: 1}", "[unclosed", "42", "0.75"})


def _value(rng: random.Random, key: str) -> str:
    while True:
        value = rng.choice(VALUES)
        if key in _TEXT_KEYS and value in _WORDS:
            continue
        if (key.isupper() or key == "discord_home_channel") and "$" in value:
            continue
        return value


ENV = ["", "OPENROUTER_API_KEY=sk-old-0123456789\n", "TELEGRAM_HOME_CHANNEL=1\nexport DISCORD_HOME_CHANNEL=2\n"]


def build(seed: int) -> tuple[dict[str, str], list[list[str]]]:
    rng = random.Random(seed)
    files = {"config.yaml": rng.choice(CONFIGS), ".env": rng.choice(ENV)}
    argvs = []
    for _ in range(12):
        key = rng.choice(KEYS)
        roll = rng.random()
        if roll < 0.6:
            argvs.append(["config", "set", *(["--force"] if rng.random() < 0.15 else []), key, _value(rng, key)])
        elif roll < 0.85:
            argvs.append(["config", "unset", key])
        else:
            argvs.append(["config", rng.choice(["get", "check"]), key][: 3 if rng.random() < 0.7 else 2])
    return files, argvs


def run(side: str, home: Path, argv: list[str]) -> tuple[int, str, str, str, object]:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home.parent / "acct"),
        "HERMES_HOME": str(home),
        "NO_COLOR": "1",
        "TERM": "dumb",
        "COLUMNS": "100",
        "LC_ALL": "C.UTF-8",
        "BENCH_HOME": str(home),
    }
    prefix = [str(launcher()), str(hermes())] if side == "main" else [str(NEW)]
    done = subprocess.run(
        [*prefix, *argv],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
        cwd=REPO if side == "new" else None,
    )
    config_text = (home / "config.yaml").read_text() if (home / "config.yaml").exists() else None
    try:
        data: object = parse(config_text) if config_text is not None else None
    except YamlError:
        data = config_text
    env_text = (home / ".env").read_text() if (home / ".env").exists() else ""
    here = str(home)
    return done.returncode, done.stdout.replace(here, "$H"), done.stderr.replace(here, "$H"), env_text, data


def _keep_stamp(old: tuple, new: tuple) -> tuple:
    """Intended: a write leaves `_config_version` as it was. `main` stamped the latest version on every
    write without running the steps in between, so those steps never ran on that file."""
    data_old, data_new = old[4], new[4]
    if isinstance(data_old, dict) and isinstance(data_new, dict) and "_config_version" in data_new:
        data_old = {**data_old, "_config_version": data_new["_config_version"]}
    return (*old[:4], data_old)


def differences(seed: int, scratch: Path) -> list[str]:
    files, argvs = build(seed)
    homes = {side: scratch / side / "h" for side in ("main", "new")}
    for home in homes.values():
        shutil.rmtree(home.parent, ignore_errors=True)
        home.mkdir(parents=True)
        (home.parent / "acct").mkdir()
        for name, text in files.items():
            if text:
                (home / name).write_text(text)
    found = []
    with ThreadPoolExecutor(2) as pool:
        initial = parse(files["config.yaml"]) if files["config.yaml"] else {}
        stamp = initial.get("_config_version")
        for index, argv in enumerate(argvs):
            old, new = pool.map(run, ("main", "new"), (homes["main"], homes["new"]), (argv, argv))
            if "Traceback" in old[2]:
                continue  # main crashed here; the new code answers with a message instead
            old = _keep_stamp(old, new)
            if index == 0 and stamp is not None and stamp < CONFIG_VERSION:
                # REASONS.md: a restored older file is upgraded even after the first boot.
                backup, = homes["new"].glob("config.yaml.bak-*")
                assert backup.read_bytes() == files["config.yaml"].encode()
                assert new[4]["_config_version"] == CONFIG_VERSION
                notice = (f"Upgraded $H/config.yaml from version {stamp} to version {CONFIG_VERSION}; "
                          f"the previous file is kept as {backup.name}.\n")
                old = (*old[:2], notice + old[2], *old[3:])
            if old != new:
                found.append(f"seed {seed} {argv}:\n  main {old}\n  new  {new}")
    return found


@pytest.mark.parametrize("seed", range(int(os.environ.get("CONFIG_DIFF_CASES", "16"))))
def test_config_writes_match_main(seed: int, tmp_path: Path) -> None:
    assert differences(seed, tmp_path) == []
