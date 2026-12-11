"""`hermes status`, `doctor` and `tools` read forms, differential: the same prepared home through main
and through new code.

Homes: fresh, a config.yaml naming a custom endpoint, the same with a `.env`. New code runs first on
its own copy and must leave the home and the user's home directory exactly as they were; main runs
on a second copy (main writes caches, logs, a SOUL.md and launchers there: an intended difference).
stdout and the exit code must be identical. A form this build does not have yet exits 69 and the
case is skipped with its reason.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

NEW = Path(sys.executable).parent / "hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
pytestmark = requires_main

CUSTOM = "model:\n  provider: custom\n  default: qwen3-coder\n  base_url: http://127.0.0.1:9/v1\n"
HOMES = {
    "fresh": {},
    "custom": {"config.yaml": CUSTOM},
    "custom-dotenv": {"config.yaml": CUSTOM, ".env": "OPENROUTER_API_KEY=sk-or-xyz\nFOO=bar\n"},
    "custom-acked": {"config.yaml": CUSTOM + "security:\n  acked_advisories: [shai-hulud-2026-05]\n"},
}
FORMS = [["status"], ["status", "--full"], ["status", "--deep"], ["doctor"], ["tools", "list"],
         ["tools", "list", "--platform", "telegram"], ["tools"], ["tools", "--summary"]]


def run(argv: list[str], root: Path, new: bool) -> tuple[str, str, int]:
    env = dict(CAPTURE, HOME=str(root / "u"), HERMES_HOME=str(root / "h"))
    if new:
        command, cwd = [str(NEW), *argv], Path(__file__).resolve().parents[2]
    else:
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)
    return done.stdout, done.stderr, done.returncode


def prepare(root: Path, files: dict[str, str]) -> Path:
    (root / "h").mkdir(parents=True)
    (root / "u").mkdir()
    for name, text in files.items():
        (root / "h" / name).write_text(text)
    return root


def tree(root: Path) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for dirpath, dirs, files in os.walk(root):
        found.update({os.path.join(dirpath, d): None for d in dirs})
        found.update({os.path.join(dirpath, f): Path(dirpath, f).read_bytes() for f in files})
    return found


@pytest.mark.parametrize("argv", FORMS, ids=" ".join)
@pytest.mark.parametrize("name", list(HOMES))
def test_read_form_matches_main(name: str, argv: list[str], tmp_path: Path) -> None:
    ours = prepare(tmp_path / "new", HOMES[name])
    before = tree(ours)
    new = run(argv, ours, new=True)
    assert tree(ours) == before, "new code changed the home"
    if new[2] == 69:
        pytest.skip(new[1].strip())
    theirs = tmp_path / "old"
    shutil.copytree(ours, theirs)
    old = run(argv, theirs, new=False)
    assert (new[0], new[2]) == (old[0], old[2])


ACKS = [["doctor", "--ack", "shai-hulud-2026-05"], ["doctor", "--ack", "nope"], ["doctor", "--ack", ""],
        ["--ignore-user-config", "doctor", "--ack", "shai-hulud-2026-05"]]
ACK_HOMES = {**HOMES,
             "odd-list": {"config.yaml": "security:\n  acked_advisories: not-a-list\n  redact_secrets: false\n"},
             "other-acks": {"config.yaml": "# mine\nsecurity:\n  acked_advisories: [older-one]\n"}}


def settings(home: Path) -> dict:
    """config.yaml's data without the version stamp main adds on every write (an intended difference)."""
    from hermes.core.config.yaml import parse

    path = home / "config.yaml"
    data = parse(path.read_text()) if path.exists() else {}
    data.pop("_config_version", None)
    return data


@pytest.mark.parametrize("argv", ACKS, ids=" ".join)
@pytest.mark.parametrize("name", list(ACK_HOMES))
def test_doctor_ack_matches_main(name: str, argv: list[str], tmp_path: Path) -> None:
    results = []
    for new in (True, False):
        root = prepare(tmp_path / ("new" if new else "old"), ACK_HOMES[name])
        out, err, code = run(argv, root, new)
        if code == 69:  # `--ack ""` is the full diagnostic run in main
            pytest.skip(err.strip())
        results.append((out, code, settings(root / "h")))
    assert results[0] == results[1]


OPENROUTER = "model:\n  provider: openrouter\n  default: anthropic/claude-sonnet-4\n"
JOBS = ('{"jobs": [{"id": "a", "enabled": true}, {"id": "b", "enabled": false}, {"id": "c"}]}')
# (files in the home, the launch environment): one case per line `hermes status` prints.
STATUS_HOMES: dict[str, tuple[dict[str, str], dict[str, str]]] = {
    "custom-openai-key": ({"config.yaml": CUSTOM, ".env": "OPENAI_API_KEY=sk-x\n"}, {}),
    "openrouter-key": ({"config.yaml": OPENROUTER, ".env": "OPENROUTER_API_KEY=sk-or-x\n"}, {}),
    "openrouter-no-key": ({"config.yaml": OPENROUTER}, {}),
    "openrouter-key-in-shell": ({"config.yaml": OPENROUTER}, {"OPENROUTER_API_KEY": "sk-or-x"}),
    "anthropic-key": ({"config.yaml": "model:\n  provider: anthropic\n  default: claude-sonnet-4-5\n",
                       ".env": "ANTHROPIC_API_KEY=sk-ant-x\n"}, {}),
    "auto-with-deepseek-key": ({"config.yaml": "model: deepseek-chat\n", ".env": "DEEPSEEK_API_KEY=sk-x\n"}, {}),
    "provider-from-env": ({".env": "HERMES_INFERENCE_PROVIDER=nous\n"}, {}),
    "unknown-provider": ({"config.yaml": "model:\n  provider: nosuch\n  default: m\n"}, {}),
    "custom-without-url": ({"config.yaml": "model:\n  provider: custom\n  default: m\n"}, {}),
    "openrouter-over-base-url": ({"config.yaml": OPENROUTER + "  base_url: http://127.0.0.1:9/v1\n",
                                  ".env": "OPENROUTER_API_KEY=sk-or-x\n"}, {}),
    "telegram": ({"config.yaml": CUSTOM, ".env": "TELEGRAM_BOT_TOKEN=123:abc\n"}, {}),
    "telegram-block-no-token": ({"config.yaml": CUSTOM + "telegram:\n  reply_to_mode: all\n"}, {}),
    "jobs": ({"config.yaml": CUSTOM, "cron/jobs.json": JOBS}, {}),
    "jobs-unreadable": ({"config.yaml": CUSTOM, "cron/jobs.json": "{not json"}, {}),
    "paused": ({"config.yaml": CUSTOM, "ESTOP": '{"reason": "maintenance", "engaged_at": "2026-12-10"}'}, {}),
    "paused-no-reason": ({"config.yaml": CUSTOM, "ESTOP": ""}, {}),
    "dashboard-gateway": ({"config.yaml": CUSTOM + "dashboard:\n  sessions: gateway\n"}, {}),
}


def prepare_files(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / "h" / name).parent.mkdir(parents=True, exist_ok=True)
        (root / "h" / name).write_text(text)
    return root


# The model layer's `resolve` picks DeepSeek from DEEPSEEK_API_KEY under `model: deepseek-chat` (and
# names the model deepseek-flash); main's turn finds no provider there ("not connected to any AI
# provider"), and its status says `Provider: Auto`. Status reports the rewrite's turn, as it must.
RESOLVER_DIFFERS = {"auto-with-deepseek-key"}


@pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.xfail(reason="the resolver differs from main's"))
                                  if n in RESOLVER_DIFFERS else n for n in STATUS_HOMES])
def test_status_matches_main(name: str, tmp_path: Path) -> None:
    """Every line of the summary, for homes that exercise each line. A home whose answer this build
    cannot state honestly exits 69 (named in the skip reason) and is not compared."""
    files, environ = STATUS_HOMES[name]
    ours = prepare(tmp_path / "new", {})
    prepare_files(ours, files)
    before = tree(ours)
    new = run_with(["status"], ours, True, environ)
    assert tree(ours) == before, "new code changed the home"
    if new[2] == 69:
        pytest.skip(new[1].strip())
    theirs = tmp_path / "old"
    shutil.copytree(ours, theirs)
    old = run_with(["status"], theirs, False, environ)
    assert (new[0], new[2]) == (old[0], old[2])


def run_with(argv: list[str], root: Path, new: bool, environ: dict[str, str]) -> tuple[str, str, int]:
    saved = dict(CAPTURE)
    CAPTURE.update(environ)
    try:
        return run(argv, root, new)
    finally:
        CAPTURE.clear()
        CAPTURE.update(saved)
