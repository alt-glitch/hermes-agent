"""The runtime footer's settings and line against `main`'s gateway/runtime_footer.py (`resolve_footer_config`,
`format_runtime_footer`) on the same inputs. Skipped unless `HERMES_BASELINE` is set."""

import os
from pathlib import Path

import pytest
from baseline import requires_baseline, run_baseline

from hermes.gateway.delivery import footer

_CODE = r"""
import json, os, sys
from gateway.runtime_footer import format_runtime_footer, resolve_footer_config
cases = json.load(sys.stdin)
out = {"settings": [], "lines": []}
for config, platform in cases["settings"]:
    resolved = resolve_footer_config(config, platform)
    out["settings"].append([resolved["enabled"], resolved["fields"]])
for case in cases["lines"]:
    out["lines"].append(format_runtime_footer(**case))
print(json.dumps(out))
"""

_SETTINGS = [
    (None, "telegram"),
    ({"display": {"runtime_footer": {"enabled": True}}}, "telegram"),
    ({"display": {"runtime_footer": {"enabled": True, "fields": ["model"]},
                  "platforms": {"telegram": {"runtime_footer": {"enabled": False}}}}}, "telegram"),
    ({"display": {"runtime_footer": {"enabled": False},
                  "platforms": {"slack": {"runtime_footer": {"enabled": True, "fields": ["cwd", "latency"]}}}}},
     "slack"),
    ({"display": {"runtime_footer": {"enabled": True, "fields": []}}}, None),
    ({"display": {"runtime_footer": "yes"}}, "discord"),
]


def _lines(home: str) -> list[dict]:
    work = os.path.join(home, "work")
    return [
        {"model": "openai/gpt-5.4", "context_tokens": 5000, "context_length": 200000, "cwd": work},
        {"model": "claude-opus", "context_tokens": 250000, "context_length": 200000, "cwd": "/srv/x",
         "fields": ["model", "context_pct", "latency"], "turn_seconds": 65.4},
        {"model": None, "context_tokens": 10, "context_length": None, "cwd": home, "turn_seconds": 0.4,
         "fields": ["latency", "model", "context_pct", "cwd", "nonsense"]},
        {"model": "a/b/c", "context_tokens": 0, "context_length": 0, "cwd": "/", "turn_seconds": 12.6,
         "fields": ["model", "latency", "cwd"]},
    ]


@requires_baseline
@pytest.mark.platforms("posix")
def test_settings_and_line_match_mains() -> None:
    home = os.path.expanduser("~")
    lines = _lines(home)
    theirs = run_baseline(_CODE, {"settings": _SETTINGS, "lines": lines})
    ours = [footer.settings(config, platform) for config, platform in _SETTINGS]
    assert [[resolved.enabled, list(resolved.fields)] for resolved in ours] == theirs["settings"]
    for case, want in zip(lines, theirs["lines"], strict=True):
        got = footer.line(case.get("fields", footer.DEFAULT_FIELDS), model=case["model"] or "",
                          context_tokens=case["context_tokens"], context_window=case["context_length"] or 0,
                          cwd=Path(case["cwd"]), seconds=case.get("turn_seconds"), home=Path(home))
        assert got == want, case
