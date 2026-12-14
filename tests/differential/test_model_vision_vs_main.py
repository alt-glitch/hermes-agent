"""`hermes.model.supports_vision` against `main`'s image routing decision, model by model.

`main` decides `agent/image_routing.py:decide_image_input_mode(provider, model, config)` from config
overrides and its models.dev catalog (here its own cached copy, put in a fresh home so nothing is
fetched); this tree reads `vision.toml`, cut from the same catalog. For every provider the table maps,
up to three models that see and three that do not are taken from `main`'s cache, plus the spellings
`main` resolves on purpose (routing variants, dotted Claude versions, vendor prefixes, Claude ids the
catalog has not caught up with, OpenCode `-vision` previews) and config overrides. `native` must be
exactly where this tree answers True.
"""

import json
import os
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot

from hermes.model import supports_vision

CACHE = Path("/home/dev/workspaces/_refs/baseline-home/models_dev_cache.json")
TABLE = Path(__file__).parents[2] / "src" / "hermes" / "model" / "vision.toml"
pytestmark = pytest.mark.skipif(not (oneshot.available() and CACHE.is_file()),
                                reason=f"needs main (HERMES_MAIN_BSH/_BIN) and its models.dev cache at {CACHE}")

SPELLINGS: list[tuple[str, str, dict[str, Any]]] = [
    ("openrouter", "openai/gpt-4o:nitro", {}), ("openrouter", "openai/gpt-4o:free", {}),
    ("anthropic", "claude-sonnet-4.5", {}), ("anthropic", "anthropic/claude-opus-4-1", {}),
    ("anthropic", "claude-opus-9-preview", {}), ("anthropic", "claude-2.1", {}),
    ("bedrock", "us.anthropic.claude-sonnet-4-5-20250929-v1:0", {}),
    ("bedrock", "arn:aws:bedrock:us-east-1:123:inference-profile/us.anthropic.claude-haiku-4-5", {}),
    ("openrouter", "anthropic/claude-fable-5", {}), ("openrouter", "claude-fable-5", {}),
    ("vertex", "google/gemini-2.5-pro", {}), ("opencode-go", "deepseek-v4-flash-vision-exp", {}),
    ("ollama-cloud", "qwen3-vl:235b", {}), ("custom", "fake-model", {}), ("custom", "gpt-4o", {}),
    ("custom", "fake-model", {"model": {"supports_vision": "yes"}}),
    ("anthropic", "claude-sonnet-4-5", {"model": {"supports_vision": "false"}}),
    ("custom", "my-vl", {"providers": {"custom": {"models": {"my-vl": {"vision": True}}}}}),
    ("custom", "my-vl", {"model": {"provider": "lab"}, "custom_providers": [
        {"name": "lab", "models": {"my-vl": {"supports_vision": 1}}}]}),
]

MAIN = """
import json, sys
from agent.image_routing import decide_image_input_mode
print(json.dumps([decide_image_input_mode(p, m, c) for p, m, c in json.load(sys.stdin)]))
"""


def cases() -> list[tuple[str, str, dict[str, Any]]]:
    catalog = json.loads(CACHE.read_text())
    mapped = tomllib.loads(TABLE.read_text())["catalogs"]
    out = list(SPELLINGS)
    for provider, name in sorted(mapped.items()):
        models = (catalog.get(name) or {}).get("models") or {}
        seeing = [m for m, e in models.items() if "image" in ((e.get("modalities") or {}).get("input") or [])]
        blind = [m for m in models if m not in seeing]
        out += [(provider, model, {}) for model in sorted(seeing)[:3] + sorted(blind)[:3]]
    return out


def test_native_exactly_where_main_routes_pictures(tmp_path: Path) -> None:
    every = cases()
    home = tmp_path / "home"
    home.mkdir()
    shutil.copy(CACHE, home / "models_dev_cache.json")
    python = oneshot.MAIN_BIN.parent / "python"
    env = dict(os.environ, BENCH_HOME=str(home), HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(tmp_path / "rt"))
    done = subprocess.run([str(oneshot.BSH), str(python), "-c", MAIN], input=json.dumps(every), env=env,
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    theirs = json.loads(done.stdout.strip().splitlines()[-1])
    ours = ["native" if supports_vision(p, m, c, requested=str((c.get("model") or {}).get("provider") or ""))
            else "text" for p, m, c in every]
    differ = [(case, main, mine) for case, main, mine in zip(every, theirs, ours, strict=True) if main != mine]
    assert not differ, f"{len(differ)} of {len(every)} differ: {differ[:20]}"
