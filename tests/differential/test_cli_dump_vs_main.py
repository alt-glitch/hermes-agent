"""`hermes dump`, differential: prepared homes through main and through new code. stdout and the exit
code must be identical but for the two lines that name the install itself (`version:`, this tree's
commit; `openai_sdk:`, a package this build does not use). New code must leave the home as it was."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

NEW = Path(sys.executable).parent / "hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
pytestmark = requires_main
INSTALL_LINES = ("version:", "openai_sdk:")

RICH = ("model:\n  provider: custom\n  default: m\n  base_url: http://x/v1\ndisplay:\n  skin: ares\n  streaming: true\n"
        "agent:\n  max_turns: 40\ntoolsets: [hermes-cli, web]\nmemory:\n  provider: honcho\n"
        "compression:\n  threshold: 0.5\nprivacy:\n  redact_pii: true\n")
# name: (files in the home, launch environment, argv after `dump`)
HOMES: dict[str, tuple[dict[str, str], dict[str, str], list[str]]] = {
    "fresh": ({}, {}, []),
    "rich": ({"config.yaml": RICH, ".env": "OPENROUTER_API_KEY=sk-or-abcdefghijklmnop\nTELEGRAM_BOT_TOKEN=1:a\n"
              "FIRECRAWL_API_KEY=''\n", "cron/jobs.json": '{"jobs": [{"id": 1}, {"id": 2, "enabled": false}]}',
              "skills/a/b/SKILL.md": "x"}, {}, []),
    "rich-show-keys": ({"config.yaml": RICH, ".env": "OPENROUTER_API_KEY=sk-or-abcdefghijklmnop\nKIMI_API_KEY=k\n"},
                       {}, ["--show-keys"]),
    "shell-key-and-backend": ({"config.yaml": "model: gpt-5\nterminal:\n  backend: docker\n"},
                              {"DEEPSEEK_API_KEY": "sk-deepseek-123456789", "TERMINAL_ENV": "ssh"}, []),
    "jobs-unreadable": ({"cron/jobs.json": "{not json"}, {}, []),
}


def run(argv: list[str], root: Path, new: bool, environ: dict[str, str]) -> tuple[str, int]:
    env = dict(CAPTURE, HOME=str(root / "u"), HERMES_HOME=str(root / "h"), **environ)
    if new:
        command, cwd = [str(NEW), *argv], Path(__file__).resolve().parents[2]
    else:
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=120, check=False)
    shown = done.stdout.replace(str(root), "<ROOT>").splitlines()
    lines = [line for line in shown if not line.startswith(INSTALL_LINES)]
    return "\n".join(lines), done.returncode


def tree(root: Path) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for dirpath, dirs, files in os.walk(root):
        found.update({os.path.join(dirpath, d): None for d in dirs})
        found.update({os.path.join(dirpath, f): Path(dirpath, f).read_bytes() for f in files})
    # The kernel keeps a copy of the last config.yaml that parsed (`main` de2d6a1b93): not dump writing.
    return {path: data for path, data in found.items()
            if not re.search(r"/h/backups(/config(/config\.yaml\.good\.[0-9-]+)?)?$", path)}


def test_dump_with_external_cloud_configuration_does_not_report_or_change_it(tmp_path: Path) -> None:
    results = []
    for side in ("old", "new"):
        root = tmp_path / side
        (root / "h").mkdir(parents=True)
        (root / "u/.aws").mkdir(parents=True)
        (root / "u/.aws/config").write_text("[profile test-only]\nregion=us-east-1\n")
        env = {"AWS_PROFILE": "test-only", "AWS_BEARER_TOKEN_BEDROCK": "test-only",
               "AWS_EC2_METADATA_DISABLED": "true", "GOOGLE_APPLICATION_CREDENTIALS": str(root / "test-only")}
        before = tree(root)
        out, code = run(["dump", "--show-keys"], root, side == "new", env)
        assert code == 0
        assert "test-only" not in out
        if side == "new":
            assert tree(root) == before
        results.append(out)
    assert results[0] == results[1]


@pytest.mark.parametrize("name", list(HOMES))
def test_dump_matches_main(name: str, tmp_path: Path) -> None:
    files, environ, argv = HOMES[name]
    results = []
    for side in ("new", "old"):
        root = tmp_path / side
        (root / "u").mkdir(parents=True)
        (root / "h").mkdir()
        for path, text in files.items():
            (root / "h" / path).parent.mkdir(parents=True, exist_ok=True)
            (root / "h" / path).write_text(text)
        before = tree(root)
        results.append(run(["dump", *argv], root, side == "new", environ))
        if side == "new":
            assert tree(root) == before, "new code changed the home"
            if results[0][1] == 69:
                pytest.skip("not in this build")
    assert results[0] == results[1]
