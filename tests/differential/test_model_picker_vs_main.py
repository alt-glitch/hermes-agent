"""The provider list a model picker shows (`model.options` in `main`, `inventory().picker` here): the same
providers, in the same order, under the same names, for a fresh home and for a home with credentials.

The TUI judge screens `pickers/01-model` and `model-steps/01-global` differed only in this list (the RPC
lead's note in `plans/model.md`). `main`'s list comes from its own builder
(`hermes_cli.inventory.build_model_options_payload(include_unconfigured=True)`, as the TUI asks for it),
run offline on the same home through `scripts/model/_picker_probe_main.py`.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from main_tree import launcher, requires_main, venv

from hermes.model import inventory

pytestmark = requires_main
PROBE = Path(__file__).resolve().parents[2] / "scripts" / "model" / "_picker_probe_main.py"
HOMES = {
    "fresh": ({"model": {"provider": "custom", "default": "fake-model", "base_url": "http://127.0.0.1:9/v1"}}, ""),
    "with keys": ({"model": {"provider": "deepseek", "default": "deepseek-chat"}},
                  "DEEPSEEK_API_KEY=sk-test-1234\nZAI_API_KEY=zk-test-1234\nOPENROUTER_API_KEY=sk-or-v1-test\n"),
}


@pytest.mark.parametrize("name", list(HOMES))
def test_the_picker_lists_mains_providers(name: str, tmp_path: Path) -> None:
    config, env = HOMES[name]
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(json.dumps(config))  # JSON is YAML
    (home / ".env").write_text(env)
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "LANG": "C.UTF-8", "BENCH_HOME": str(home)}
    done = subprocess.run(["unshare", "-rn", str(launcher()), str(venv() / "bin" / "python"), str(PROBE)],
                          env=environ, capture_output=True, text=True, timeout=180)
    main = json.loads(done.stdout.strip().splitlines()[-1])
    keys = dict(line.split("=", 1) for line in env.splitlines() if "=" in line)
    ours = inventory(home, config, keys).picker
    assert [v.id for v in ours] == [r["slug"] for r in main]
    # Offline, `main` names a provider it holds a key for by its id (its display names come from the
    # models.dev catalogue it cannot fetch here); the names of the others are its static ones.
    # Without a configured endpoint `main` names the custom row by its id; this build keeps "Custom
    # endpoint" (contracts/intended/REASONS.md, model round 3).
    named = [(v.label, r["name"]) for v, r in zip(ours, main, strict=True) if not r["auth"] and r["slug"] != "custom"]
    assert [a for a, _ in named] == [b for _, b in named]
