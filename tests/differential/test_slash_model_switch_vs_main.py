"""Parse and scope the same commands through the original model switch boundary."""

from pathlib import Path

from main_tree import requires_main
from tests.differential.test_model_credentials_vs_main import run_main

from hermes.slash.model import parse

CASES = [
    "", "default", "reset", "ReSeT", "vendor/reset", "model:7b --provider custom:lab",
    "some/id --reasoning high --session", "m --global --reasoning disabled", "m --once",
    "--provider openrouter", "--once --provider relay", "m --refresh", "m \u2013session —reasoning low",
    "m ―global \u2012provider custom", "m --once --global", "--once", "m --reasoning bad", "reset --session",
]
MODELS = [None, {}, "flat", {"provider": "relay"}, {"default": "small"},
          {"default": "small", "persist_switch_by_default": True}]
MAIN = """
import json
from unittest.mock import patch
from hermes_cli.model_switch import parse_model_switch_args, resolve_persist_behavior
from hermes_constants import parse_reasoning_effort

def check(line):
    f = parse_model_switch_args(line)
    if f.errors:
        return f.error_messages()
    effort = parse_reasoning_effort(f.reasoning_effort)
    saves = []
    for model in models:
        with patch('hermes_cli.config.load_config', return_value={'model': model}):
            saves.append(not f.is_reset and resolve_persist_behavior(
                f.is_global, f.is_session, f.is_once, f.explicit_provider))
    return [f.target, f.explicit_provider, effort.get('effort', 'none') if effort else '',
            f.scope, f.force_refresh, f.is_reset, saves]

print(json.dumps([check(line) for line in cases]))
"""


def _result(line: str) -> list[object]:
    try:
        f = parse(line)
    except ValueError as exc:
        return [str(exc)]
    return [f.target, f.provider, f.reasoning, f.scope, f.refresh, f.reset, [f.persist(m) for m in MODELS]]


@requires_main
def test_model_switch_flags_and_defaults(tmp_path: Path) -> None:
    expected = run_main(f"cases={CASES!r}\nmodels={MODELS!r}\n" + MAIN, tmp_path)
    assert len(expected) == len(CASES)
    assert [_result(line) for line in CASES] == expected
