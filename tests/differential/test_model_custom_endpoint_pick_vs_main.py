"""A provider name the user typed picks the same configured endpoint as in `main`: the same `providers:` key or the
same legacy `custom_providers:` entry, or none (then it is a built-in provider, or unknown).

`main`: `hermes_cli.runtime_provider_custom.named_custom_provider_config_path` (reads no credential). Here:
`hermes.model.custom_endpoints.select` with the catalog's provider ids as the built-ins, as profile seeding and the
model picker call it. The names are what users write (`custom:<key>`, a bare key, an entry's display name in any
case and spacing, a built-in's own id such as `openrouter`, a built-in's alias such as `kimi`, `auto`, blank); the
configs mix `providers:` entries (switched off by `enabled: false` in any spelling, without a URL, with `api`, `url`
or `base_url`, named or not) with legacy list entries (URL under any of its spellings, non-mapping junk). Seeded,
3000 picks. Two shapes where the rewrite picks and `main` does not are pinned below as strict xfails.
"""

import json
import random
from typing import Any

import pytest
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.model.custom_endpoints import select
from hermes.model.provider_table import catalog

MAIN = (
    "import json, sys\n"
    "from hermes_cli.runtime_provider_custom import named_custom_provider_config_path\n"
    "out = []\n"
    "for case in json.load(sys.stdin):\n"
    "    path = named_custom_provider_config_path(case['name'], case['config'])\n"
    "    out.append(list(path) if path else None)\n"
    "print(json.dumps(out))\n"
)

KEYS = ["work", "Local LLM", "openrouter", "kimi", "my-box", "ollama", "nous", "lab_2"]
DISPLAY = ["Work", "local llm", "My Box", "Ollama", "Lab 2", "OpenRouter", "", None]
URL_KEYS = ["api", "url", "base_url"]
LEGACY_URL_KEYS = ["api", "url", "base_url", "baseUrl"]
URLS = ["http://127.0.0.1:11434/v1", "https://lab.example/v1", ""]
ENABLED = [True, False, "false", "No", "off", "0", "yes", None]


def provider_entry(rng: random.Random) -> Any:
    if rng.random() < 0.05:
        return rng.choice(["junk", 3, None])
    entry: dict[str, Any] = {}
    if rng.random() < 0.7:
        entry[rng.choice(URL_KEYS)] = rng.choice(URLS)
    if (name := rng.choice(DISPLAY)) is not None and rng.random() < 0.5:
        entry["name"] = name
    if rng.random() < 0.3:
        entry["enabled"] = rng.choice(ENABLED)
    if rng.random() < 0.3:
        entry["default_model"] = "m"
    return entry


def legacy_entry(rng: random.Random) -> Any:
    if rng.random() < 0.05:
        return rng.choice(["junk", 3])
    entry: dict[str, Any] = {"name": rng.choice([k for k in KEYS] + ["Work", "Lab 2"])}
    if rng.random() < 0.8:
        entry[rng.choice(LEGACY_URL_KEYS)] = rng.choice(URLS)
    return entry


def config(rng: random.Random) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if rng.random() < 0.8:
        out["providers"] = {key: provider_entry(rng) for key in rng.sample(KEYS, rng.randint(0, 4))}
    if rng.random() < 0.6:
        out["custom_providers"] = [legacy_entry(rng) for _ in range(rng.randint(0, 3))]
    return out


def name(rng: random.Random) -> str:
    base = rng.choice([*KEYS, "Work", "LOCAL LLM", "local-llm", "Lab 2", "kimi-coding", "auto", "", "unknown"])
    return rng.choice(["", "custom:", " "]) + base if rng.random() < 0.4 else base


def ours(config: dict[str, Any], typed: str) -> list[Any] | None:
    found = select(config, typed, frozenset(catalog().providers))
    return None if found is None else ["providers" if isinstance(found[0], str) else "custom_providers", found[0]]


@requires_baseline
def test_a_typed_name_picks_the_endpoint_main_picks() -> None:
    rng = random.Random(1912)
    cases = [{"name": name(rng), "config": config(rng)} for _ in range(3000)]
    theirs = run_baseline(MAIN, cases)
    mine = [ours(case["config"], case["name"]) for case in cases]
    differ = [(c, m, t) for c, m, t in zip(cases, mine, theirs, strict=True) if m != t]
    assert not differ, f"{len(differ)} of {len(cases)} differ; first: {json.dumps(differ[:3])[:3000]}"


# Where the rewrite picks an endpoint `main` does not (handed to the model layer's owner): a legacy entry's
# `provider_key` is no name in main (its list view drops the field); a `providers:` entry whose URL is only under
# `baseUrl` has no URL in main's `providers:` scan, so a legacy entry of the same name wins there.
GAPS = {
    "legacy provider_key": ({"custom_providers": [{"name": "Lab", "base_url": "http://x/v1", "provider_key": "work"}]},
                            "work"),
    "providers baseUrl": ({"providers": {"work": {"baseUrl": "http://x/v1"}},
                           "custom_providers": [{"name": "work", "base_url": "http://y/v1"}]}, "work"),
}


@requires_baseline
@pytest.mark.xfail(strict=True, reason="custom endpoint names: two shapes main does not pick (plans/gateway-v1.md "
                   "'From proofs' 17:0x)")
@pytest.mark.parametrize("gap", sorted(GAPS))
def test_the_shapes_main_does_not_pick(gap: str) -> None:
    config, typed = GAPS[gap]
    assert ours(config, typed) == run_baseline(MAIN, [{"name": typed, "config": config}])[0]
