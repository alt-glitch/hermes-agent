"""`hermes config migrate`, differential: the same prepared home through main and through new code.

Each tree runs on its own copy of the home with stdin closed (main's questions read end of file).
stdout, the exit code, config.yaml's data and `.env`'s bytes must match. New code writes
`config.yaml.lock` beside a file it changes and main writes caches and logs: neither is compared.
"""

import random
from pathlib import Path

import pytest
from main_tree import requires_main
from test_cli_status_vs_main import prepare, run

pytestmark = requires_main

CURRENT = "_config_version: 57\n"
HOMES = {
    "fresh": {},
    "current": {"config.yaml": CURRENT + "model:\n  provider: custom\n  default: m1\n"},
    "current-tirith": {"config.yaml": "# keep me\n" + CURRENT + "security:\n  tirith_enabled: true\n"
                       "  tirith_path: /opt/t\n  redact_secrets: false\n"},
    "current-cache-5m": {"config.yaml": CURRENT + "prompt_caching:\n  cache_ttl: 5m\n"},
    "dotenv": {"config.yaml": CURRENT, ".env": "OPENROUTER_API_KEY=sk-or\nEXA_API_KEY=e\n# note\n\nFAL_KEY=f\n"},
    "dotenv-untidy": {".env": "OPENROUTER_API_KEY=sk-or   \n  EXA_API_KEY=e\n"},
    "older": {"config.yaml": "_config_version: 40\nmodel: m1\n"},
    "unstamped": {"config.yaml": "model: m1\n"},
    "newer": {"config.yaml": "_config_version: 99\n"},
    "mcp-review": {"config.yaml": CURRENT + "mcp_servers:\n  demo:\n    command: echo\n    args: [hermes-0day]\n"},
    "mcp": {"config.yaml": CURRENT + "mcp_servers:\n  x:\n    command: npx\n"},
    "declared": {"config.yaml": CURRENT, "skills/demo/SKILL.md":
                 "---\nname: demo\nmetadata:\n  hermes:\n    config:\n"
                 "      - {key: demo.region, description: Choose region, default: west}\n---\nbody\n"},
    "too-old": {"config.yaml": "_config_version: 11\nmodel: m1\n"},
    "toolsets": {"config.yaml": CURRENT + "platform_toolsets:\n  cli: [missing-toolset]\n"},
    "skills": {"config.yaml": CURRENT, "skills/demo/SKILL.md": "---\nname: demo\n---\nbody\n"},
}


def every_setting(value: str) -> str:
    from hermes.cli.commands.config.keys import env_settings

    return "".join(f"{setting.name}={value}\n" for setting in env_settings())


def settled(home: Path) -> tuple[dict, bytes | None]:
    from hermes.core.config.yaml import parse

    config, env = home / "config.yaml", home / ".env"
    return (parse(config.read_text()) if config.exists() else {}), (env.read_bytes() if env.exists() else None)


def check(files: dict[str, str], tmp_path: Path) -> None:
    results = []
    for new in (True, False):
        root = prepare(tmp_path / ("new" if new else "old"), {})
        for name, text in files.items():
            (root / "h" / name).parent.mkdir(parents=True, exist_ok=True)
            (root / "h" / name).write_text(text)
        out, _, code = run(["config", "migrate"], root, new)
        results.append((out.replace(str(root / "h"), "$HOME"), code, settled(root / "h")))
    assert results[0] == results[1]


@pytest.mark.parametrize("name", list(HOMES))
def test_migrate_matches_main(name: str, tmp_path: Path) -> None:
    check(HOMES[name], tmp_path)


@pytest.mark.parametrize("seed", range(8))
def test_migrate_with_settings_set_matches_main(seed: int, tmp_path: Path) -> None:
    """Some or all optional settings set: the listing shrinks, and with none left and no step due the
    config is up to date."""
    rng = random.Random(seed)
    lines = every_setting("v").splitlines(keepends=True)
    kept = lines if seed < 2 else rng.sample(lines, rng.randint(0, len(lines)))
    files = {".env": "".join(kept)}
    if rng.random() < 0.6:
        files["config.yaml"] = rng.choice(list(HOMES.values())[1:4])["config.yaml"]
    check(files, tmp_path)
