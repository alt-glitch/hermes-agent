"""A conversation's hosted tools (harness 15: `web_search` run by OpenAI on Codex with the openai-native backend) are
decided once with its tools and pinned with them: a resumed conversation sends the same tools[] and the same swap,
even after config.yaml changed, until something rebuilds its tools (as every other surface change)."""

import os
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.tools.registry.surface import build
from hermes.tools.registry.types import SurfaceContext

NATIVE = "model:\n  provider: openai-codex\n  default: gpt-5.5\nweb:\n  search_backend: openai-native\n"


def _surface(home: Path, provider: str = "openai-codex"):  # type: ignore[no-untyped-def]
    config = ConfigStore(home).load(lookup={}.get)
    return build(SurfaceContext("cli", "gpt-5.5", provider, False, config,
                                {"HERMES_HOME": str(home), "PATH": os.environ.get("PATH", "")}))


def test_the_swap_is_pinned_with_the_tools_and_survives_a_config_change(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(NATIVE)
    first = _surface(tmp_path)
    assert first.hosted == {"web_search"} and "web_search" in first.names
    pin = first.to_json("v")
    (tmp_path / "config.yaml").write_text(NATIVE.replace("openai-native", "firecrawl"))
    rebuilt = _surface(tmp_path)
    assert rebuilt.hosted == frozenset()
    resumed = rebuilt.pinned(pin)
    assert resumed.hosted == {"web_search"} and resumed.tools == first.tools


def test_only_the_codex_route_hosts_it(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(NATIVE)
    assert _surface(tmp_path, "openrouter").hosted == frozenset()
