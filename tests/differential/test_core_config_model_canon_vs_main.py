"""The `model:` section's load/save canon is `main`'s: every config.yaml shape gives the same tree after
`hermes.core.config.layers.canonical_model` here as after `main`'s
`hermes_cli.config_model_section._normalize_root_model_keys`, which both run on every config load and save.

This decides which model and endpoint a turn uses: root `provider:`/`base_url:` from older layouts, the `api_base`
alias, `model: {name: ...}` from custom-provider guides, a nested `{provider, model}` mapping, an unquoted
`provider: 2`. Trees are generated (seeded, 4000 of them) from those shapes with empty, `auto`, padded and non-text
values; the warnings for discarded nested keys must say the same (main warns once per process: its record is
cleared per tree, as each tree here is a fresh load).
"""

import json
import logging
import random

import pytest
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.core.config import layers

MAIN = (
    "import json, sys, logging\n"
    "from hermes_cli.config_model_section import _normalize_root_model_keys\n"
    "import hermes_cli.config_providers as providers\n"
    "class Keep(logging.Handler):\n"
    "    def emit(self, record): said.append(record.getMessage())\n"
    "logging.getLogger('hermes_cli.config').addHandler(Keep(logging.WARNING))\n"
    "out = []\n"
    "for tree in json.load(sys.stdin):\n"
    "    said = []\n"
    "    providers._PROVIDER_NORMALIZE_WARNED.clear()   # once per process there; each tree is a fresh load here\n"
    "    out.append([_normalize_root_model_keys(tree), said])\n"
    "print(json.dumps(out))\n"
)

TEXT = ["", " ", "auto", "openrouter", " anthropic ", "custom:local", "gpt-5", " claude-x ", "http://h:1/v1"]
ODD = [None, 0, 2, True, 128000, ["a"], {}]
KEYS = ["provider", "base_url", "context_length", "api_base"]


def value(rng: random.Random) -> object:
    return rng.choice(TEXT) if rng.random() < 0.75 else rng.choice(ODD)


def nested(rng: random.Random) -> dict[str, object]:
    keys = rng.sample(["model", "default", "provider", "base_url", "name", "extra"], rng.randint(0, 4))
    return {key: value(rng) for key in keys}


def tree(rng: random.Random) -> dict[str, object]:
    out: dict[str, object] = {key: value(rng) for key in rng.sample(KEYS, rng.randint(0, 3))}
    shape = rng.random()
    if shape < 0.15:
        return out
    if shape < 0.3:
        out["model"] = value(rng)
        return out
    model: dict[str, object] = {}
    for key in rng.sample(["default", "model", "name", "provider", "base_url", "api_base", "context_length",
                           "api_mode"], rng.randint(0, 5)):
        model[key] = nested(rng) if key in ("default", "model", "name") and rng.random() < 0.3 else value(rng)
    out["model"] = model
    if rng.random() < 0.2:
        out["terminal"] = {"cwd": "."}
    return out


def ours(trees: list[dict[str, object]], caplog: pytest.LogCaptureFixture) -> list[list[object]]:
    out: list[list[object]] = []
    for t in trees:
        caplog.clear()
        section = layers.canonical_model(json.loads(json.dumps(t)))
        out.append([section, [r.getMessage() for r in caplog.records if r.name == "hermes.core.config.layers"]])
    return out


@requires_baseline
def test_the_model_section_is_canonical_as_mains(caplog: pytest.LogCaptureFixture) -> None:
    rng = random.Random(20261219)
    trees = [tree(rng) for _ in range(4000)]
    theirs = run_baseline(MAIN, trees)
    with caplog.at_level(logging.WARNING, logger="hermes.core.config.layers"):
        mine = ours(trees, caplog)
    differ = [(t, m, e) for t, m, e in zip(trees, mine, theirs, strict=True) if m != e]
    assert not differ, f"{len(differ)} of {len(trees)} differ; first: {differ[:3]}"
