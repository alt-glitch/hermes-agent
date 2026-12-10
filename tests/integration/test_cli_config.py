"""`hermes config show` / `config get` on new code against the original code, on generated homes.

Each case is a home built from a seeded generator (config.yaml shapes, `.env`, keys set only in
the process environment, a managed overlay, profiles, a sticky profile, skills that declare
settings, a broken config with and without a last good copy). Both trees run the same argv on
their own copy of the home; stdout, stderr and the exit code must match byte for byte once the
home path and the install folder are replaced by placeholders. Skipped when the baseline venv
is absent.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REFS = Path("/home/dev/workspaces/_refs")
BASELINE = REFS / "hermes-baseline"
BASELINE_HERMES = REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/hermes"
NEW_HERMES = ROOT / ".venv/bin/hermes"

pytestmark = pytest.mark.skipif(not BASELINE_HERMES.exists(), reason="baseline venv absent")


@dataclass
class Case:
    name: str
    files: dict[str, str] = field(default_factory=dict)  # home-relative path -> text
    env: dict[str, str] = field(default_factory=dict)  # process environment extras
    argvs: list[list[str]] = field(default_factory=list)


def _pick(rng: random.Random, *options):
    return rng.choice(options)


def _config(rng: random.Random) -> dict:
    """A config tree touching every key `config show` reads, often with unusual values."""
    c: dict = {}
    if rng.random() < 0.8:
        c["model"] = _pick(rng, "", "anthropic/claude-sonnet-4", {"default": "m1", "provider": "openrouter"},
                           {"model": "m2", "api_key": "sk-abcdefghijklmnop"}, {"name": "m3"}, "${MY_MODEL}",
                           "${env:MY_MODEL}", None, {"default": "m4", "base_url": "http://x", "api_key": "short"},
                           {"default": "m5", "api_base": "http://y"})
    if rng.random() < 0.2:
        c["provider"] = "nous"
    if rng.random() < 0.5:
        c["agent"] = {"max_turns": _pick(rng, 90, "unlimited", None, -1, "120")}
    elif rng.random() < 0.2:
        c["max_turns"] = 50
    if rng.random() < 0.6:
        d = c["display"] = {"personality": _pick(rng, "pirate", " Pirate ", "none", "custom1", "unknown", "", "DEFAULT")}
        for key in ("show_reasoning", "bell_on_complete", "bell_on_prompt"):
            if rng.random() < 0.4:
                d[key] = _pick(rng, False, True, "no", 0, 1)
        if rng.random() < 0.3:
            d["user_message_preview"] = _pick(rng, {"first_lines": 5, "last_lines": 0}, "bad", {"first_lines": "x"})
        if rng.random() < 0.3:
            c[_pick(rng, "personalities", "agent")] = ({"custom1": "be terse"} if rng.random() < 0.5
                                                        else {"personalities": {"Custom1": "x"}})
    if rng.random() < 0.7:
        t = c["terminal"] = {"backend": _pick(rng, "local", "docker", "modal", "daytona", "vercel_sandbox", "ssh", "weird")}
        for key, values in (("cwd", ("~/proj", ".", "/abs/x", "auto")), ("timeout", (30, "60", None)),
                            ("docker_image", ("img:1",)), ("modal_image", ("modal:2",)), ("vercel_runtime", ("node22",)),
                            ("ssh_host", ("cfg.example",)), ("ssh_user", ("alice",))):
            if rng.random() < 0.4:
                t[key] = rng.choice(values)
    if rng.random() < 0.4:
        c["timezone"] = _pick(rng, "Europe/Berlin", "", 5, None)
    if rng.random() < 0.6:
        comp = c["compression"] = {"enabled": _pick(rng, True, True, False, "no")}
        for key, values in (("threshold", (0.75, 1, True)), ("threshold_tokens", (100000, "abc", 0, -5, "2000")),
                            ("target_ratio", (0.3, 0)), ("protect_last_n", (5, "x")), ("protect_first_n", (0,))):
            if rng.random() < 0.5:
                comp[key] = rng.choice(values)
        if rng.random() < 0.2:
            comp["compressor"] = {"enabled": True}
    if rng.random() < 0.4:
        c["auxiliary"] = {"compression": {"model": _pick(rng, "", "small"), "provider": _pick(rng, "auto", "nous", "")},
                          "vision": {"provider": _pick(rng, "auto", "gemini"), "model": _pick(rng, "", "v1")}}
    if rng.random() < 0.3:
        c["security"] = {"redact_secrets": _pick(rng, False, "off", True, 1, 0)}
    if rng.random() < 0.3:
        c["providers"] = {"myprov": {"api_key": "sk-provsecret12345", "models": {"grok-4.6": {"context_length": 1000}}}}
        c["custom_providers"] = [{"name": "c", "api_key": "abcdefghijklmnopq", "base_url": "http://c"}]
    if rng.random() < 0.3:
        c["platforms"] = {"telegram": {"token": "123456:ABCDEFGHIJKLMNOP", "streaming": False}}
        c["gateway"] = {"platforms": {"discord": {"token": "${DISCORD_BOT_TOKEN}"}}}
    if rng.random() < 0.3:
        c.update({"foo": "bar", "my_custom": 3, "MY_SETTING": "from-config"})
    return c


_DOTENV = ["OPENROUTER_API_KEY=sk-or-v1-0123456789abcdef", "FAL_KEY=short", "EXA_API_KEY=",
           "ANTHROPIC_TOKEN=ant-token-0123456789", "TELEGRAM_BOT_TOKEN=999:telegramtoken", "HERMES_MAX_ITERATIONS=60",
           "TERMINAL_SSH_HOST=env.example", "HERMES_REDACT_SECRETS=false", "MY_MODEL=from-dotenv",
           "TAVILY_API_KEY='tvly-$NOT_EXPANDED-1234'", 'PARALLEL_API_KEY="par allel key 123"', "export FOO=bar",
           "VERCEL_OIDC_TOKEN=oidc", "MODAL_TOKEN_ID=mid", "DAYTONA_API_KEY=day", "MY_SETTING=from-dotenv",
           "HERMES_HOME=/elsewhere", "CHAINED=${MY_MODEL}-x", "GITHUB_TOKEN=ghp_0123456789abcdefghij"]
_PROCESS = {"OPENROUTER_API_KEY": "sk-or-process-0123456789", "DISCORD_BOT_TOKEN": "discord-token-0123456789",
            "MY_MODEL": "from-process", "HERMES_ACP_AUTH_METHOD": "x", "TERMINAL_ENV": "docker",
            "HERMES_REDACT_SECRETS": "0", "TERMINAL_SSH_USER": "bob", "BROWSER_USE_API_KEY": "bu-0123456789abcd"}
_GET_KEYS = [["model"], ["model.default"], ["model", "--json"], ["agent.max_turns"], ["terminal.backend"],
             ["display"], ["compression", "--json"], ["OPENROUTER_API_KEY"], ["openrouter_api_key"], ["TERMINAL_ENV"],
             ["TERMINAL_SSH_HOST"], ["model.api_key"], ["model.api_key", "--raw"], ["custom_providers"],
             ["providers", "--raw"], ["providers.myprov.models.grok-4.6.context_length"], ["nonexist.key"],
             ["compression.compressor.enabled"], ["compresion.threshold"], ["foo"], ["platforms.telegram.streaming"],
             ["gateway.platforms.discord.token"], ["platforms"], ["security"], ["MY_SETTING"], ["CHAINED"],
             ["GITHUB_TOKEN", "--raw"], ["moa.presets.x.fanout"], ["stt.provider"], ["terminal"], [], [""],
             ["display.personality", "--json"], ["skills.config"]]


def build_case(seed: int) -> Case:
    rng = random.Random(seed)
    case = Case(f"case{seed}")
    shape = rng.random()
    if shape < 0.06:
        case.files["config.yaml"] = rng.choice(["", "# only a comment\n", "model: [unclosed\n"])
        if rng.random() < 0.5:
            case.files["backups/config/config.yaml.good.20260101-000000"] = "model: last/good\n"
    elif shape < 0.92:
        case.files["config.yaml"] = json.dumps(_config(rng), indent=1)
    if rng.random() < 0.6:
        case.files[".env"] = "\n".join(rng.sample(_DOTENV, rng.randint(1, len(_DOTENV)))) + "\n"
    case.env = {k: v for k, v in _PROCESS.items() if rng.random() < 0.3}
    if rng.random() < 0.15:
        case.files["managed/config.yaml"] = json.dumps(_pick(rng, {"model": "managed/x"}, {"terminal": {"backend": "ssh"}},
                                                             {"security": {"redact_secrets": False}}))
        if rng.random() < 0.5:
            case.files["managed/.env"] = "TELEGRAM_BOT_TOKEN=managed-telegram\nMY_MODEL=managed\n"
        case.env["HERMES_MANAGED_DIR"] = "{home}/managed"
    if rng.random() < 0.2:
        case.files["skills/demo/SKILL.md"] = (
            "---\nname: demo\nmetadata:\n  hermes:\n    config:\n      - key: demo.path\n        description: Where\n"
            "        default: ~/notes\n      - key: demo.mode\n        description: Mode\n---\nbody\n")
        case.files["skills/other/SKILL.md"] = "---\nname: other\nplatforms: [windows]\nmetadata: {hermes: {config: {key: x, description: y}}}\n---\n"
    prefix: list[str] = []
    if rng.random() < 0.25:
        case.files["profiles/work/config.yaml"] = json.dumps(_config(rng))
        if rng.random() < 0.5:
            case.files["profiles/work/.env"] = "OPENROUTER_API_KEY=sk-or-work-0123456789\n"
        if rng.random() < 0.5:
            case.files["active_profile"] = "work\n"
        elif rng.random() < 0.6:
            prefix = ["-p", "work"]
    case.argvs = [[*prefix, "config", *rng.choice([["show"], [], ["show"]])]]
    case.argvs += [[*prefix, "config", "get", *k] for k in rng.sample(_GET_KEYS, 5)]
    return case


def materialize(case: Case, home: Path) -> dict[str, str]:
    for rel, text in case.files.items():
        path = home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    home.mkdir(parents=True, exist_ok=True)
    return {k: v.replace("{home}", str(home)) for k, v in case.env.items()}


def _env(home: Path, fake_home: Path, extra: dict[str, str]) -> dict[str, str]:
    return {"PATH": "/usr/bin:/bin", "HOME": str(fake_home), "COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb",
            "LC_ALL": "C.UTF-8", "TZ": "UTC", "HERMES_HOME": str(home), **extra}


def run(tree: str, home: Path, fake_home: Path, argv: list[str], extra: dict[str, str]) -> tuple[int, str, str]:
    env = _env(home, fake_home, extra)
    if tree == "old":
        env["BENCH_HOME"] = str(home)
        cmd = [str(REFS / "b.sh"), str(BASELINE_HERMES), *argv]
    else:
        env["HERMES_ASSERT_NEW"] = "1"
        cmd = [str(ROOT / ".venv/bin/python"), str(NEW_HERMES), *argv]
    done = subprocess.run(cmd, check=False, env=env, capture_output=True, text=True, timeout=120,
                          cwd=BASELINE if tree == "old" else ROOT)
    install = str(BASELINE if tree == "old" else ROOT)

    def norm(text: str) -> str:
        return text.replace(str(home), "$HERMES_HOME").replace(install, "$INSTALL")

    return done.returncode, norm(done.stdout), norm(done.stderr)


def intended(old: tuple[int, str, str]) -> tuple[int, str, str]:
    """The old output with its known-wrong stderr fixed: the `${env:X}` warning named
    `~/.hermes/.env` for every profile and came twice (two startup readers expanded the file)."""
    code, out, err = old
    lines, seen = [], set()
    for line in err.splitlines(keepends=True):
        if line.startswith("Config ref "):
            if line in seen:
                continue
            seen.add(line)
            line = line.replace("(check ~/.hermes/.env)", "(check .env)")
        lines.append(line)
    return code, out, "".join(lines)


def differences(case: Case, scratch: Path) -> list[str]:
    """Each argv whose (exit, stdout, stderr) differs between the trees, with both outputs."""
    fake_home = scratch / "account"
    fake_home.mkdir(parents=True, exist_ok=True)
    homes = {tree: scratch / tree / case.name for tree in ("old", "new")}
    for home in homes.values():
        shutil.rmtree(home, ignore_errors=True)
    extras = {tree: materialize(case, home) for tree, home in homes.items()}
    # The old CLI copies a broken config.yaml into backups/ on its first run and says so once;
    # the new code writes nothing (intended), so the comparison starts from the old's second run.
    run("old", homes["old"], fake_home, [*case.argvs[0][:-1], "path"] if case.argvs[0][-1] == "show"
        else [*case.argvs[0], "path"], extras["old"])
    jobs = [(tree, argv) for argv in case.argvs for tree in ("old", "new")]
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda job: run(job[0], homes[job[0]], fake_home, job[1], extras[job[0]]), jobs))
    out = []
    for i, argv in enumerate(case.argvs):
        old, new = intended(results[2 * i]), results[2 * i + 1]
        if old != new:
            out.append(f"{case.name} {argv}:\n--- old {old}\n+++ new {new}")
    return out


@pytest.mark.parametrize("seed", range(12))
def test_config_matches_baseline(seed: int, tmp_path: Path) -> None:
    assert differences(build_case(seed), tmp_path) == []
