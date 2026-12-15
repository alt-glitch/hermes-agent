"""How often a home's secret sources are pulled: once per CLI command, every time for the long-lived callers.

`main` pulls a home's sources once when a process starts and again only where it resets the mark (a cron tick, a
session the desktop opens). Here a CLI command's start-up report and its own environment share one pull
(`for_command`), while the gateway's profiles and ACP sessions (`for_home`) pull each time they build an environment,
so a rotated value reaches them; `cache_ttl_seconds: 0` keeps the sources' own cache out of the way. The vault is a
stand-in `bws` that answers from a file and counts its runs.
"""

import json
import os
from pathlib import Path

from hermes import secrets

PROJECT = "0d5b2bd6-1c2f-4d73-9b1e-3a4c5d6e7f80"
BWS = """#!/usr/bin/env python3
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(root, "runs.log"), "a") as log:
    log.write("bws\\n")
print(json.dumps([{"key": k, "value": v} for k, v in json.load(open(os.path.join(root, "vault.json"))).items()]))
"""


def _world(tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    home, tools = tmp_path / "home", tmp_path / "tools"
    home.mkdir()
    tools.mkdir()
    (tools / "bws").write_text(BWS)
    (tools / "bws").chmod(0o755)
    (tools / "vault.json").write_text(json.dumps({"OPENAI_API_KEY": "sk-first"}))
    (home / "config.yaml").write_text(f"secrets:\n  bitwarden:\n    enabled: true\n    project_id: {PROJECT}\n"
                                      "    cache_ttl_seconds: 0\n")
    environ = {"PATH": f"{tools}:{os.environ['PATH']}", "HOME": str(tmp_path), "BWS_ACCESS_TOKEN": "0.token"}
    return home, environ, tools


def _rotate(tools: Path) -> None:
    (tools / "vault.json").write_text(json.dumps({"OPENAI_API_KEY": "sk-rotated"}))


def _runs(tools: Path) -> int:
    return len((tools / "runs.log").read_text().splitlines())


def test_a_long_lived_caller_sees_a_rotated_value(tmp_path: Path) -> None:
    home, environ, tools = _world(tmp_path)
    assert secrets.for_home(home, environ)["OPENAI_API_KEY"] == "sk-first"
    _rotate(tools)
    assert secrets.for_home(home, environ)["OPENAI_API_KEY"] == "sk-rotated"
    assert _runs(tools) == 2


def test_a_command_pulls_once_for_its_report_and_its_environment(tmp_path: Path) -> None:
    home, environ, tools = _world(tmp_path)
    assert secrets.startup_report(home, environ) == ["  Bitwarden Secrets Manager: applied 1 secret"]
    _rotate(tools)
    assert secrets.for_command(home, environ)["OPENAI_API_KEY"] == "sk-first"   # the report's pull, not a second
    assert _runs(tools) == 1
